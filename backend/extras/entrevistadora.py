"""Entrevistadora: simula a entrevista de emprego, uma pergunta por vez, e cobra os pontos fracos.

"faz uma entrevista comigo", "entrevista sobre Docker, 5 perguntas", "entrevista em inglês",
"me prepara para a entrevista", "como estou para entrevista?".

Com a entrevista aberta, tudo que o Senhor diz e resposta. traduzir() guarda o texto e poe uma
marca no lugar: sem isso "abro uma transação..." seria lido como pedido de abrir um programa.
A nota vem da regra (_entrevistadora/correcao); o modelo local so escreve um comentario.
"""
from __future__ import annotations

import contextvars
import logging
import re
import threading
import time

from core.identidade import chamado
import extras
from extras._entrevistadora import memoria
from extras._entrevistadora.correcao import Correcao, banco, corrigir, norm, pergunta as achar, temas_em

log = logging.getLogger("jarvis.extras.entrevistadora")

PASSO = "Corrigindo a sua resposta"
PADRAO, CURTA, MAXIMO = 5, 4, 15
COMENTARIO_S = 8
_COMANDO = "(comando da entrevista)"
_RESPOSTA = "(resposta da entrevista)"

_recebidas: dict[tuple[str, str], str] = {}       # (sessao, marca) -> o que foi dito
_trava = threading.RLock()


# ── Entender ─────────────────────────────────────────────────────────────────

_CHAMADO = r"^(?:(?:ei|ok|oi|hey|entao|por favor|friday|jarvis|please) )*"
_PEDIR = (r"(?:(?:eu )?(?:pode|podemos|poderia|vamos|bora|quero|queria|gostaria de|da pra|consegue|can you|let s|i want to) )?(?:me )?")
_VERBO = (r"(?:faz(?:er)?|faca|comec\w+|inici\w+|simul(?:a|ar|e)|treinar?|treine|praticar?|do|start|run|practice|have) (?:comigo )?")
_INICIAR = re.compile(
    rf"{_CHAMADO}{_PEDIR}(?:{_VERBO}(?:(?:uma?|a|an|outra|nova|minha|para|pra|another|mock|job|technical|for) )*"
    r"(?:(?:simulacao|simulado|treino) (?:de |da )?(?:uma )?)?(?:entrevista|interview)|entrevist(?:a|e|ar) me|"
    r"(?<=me )entrevist(?:a|e|ar)|interview me)\b(?P<resto>.*)$")
_SO_NOME = re.compile(rf"{_CHAMADO}(?:uma )?(?:entrevista|interview)(?P<resto> (?:simulada|tecnica|de|sobre|em|about|in|on)\b.*)$")
_PREPARAR = re.compile(
    rf"{_CHAMADO}(?:(?:eu )?(?:pode|quero|preciso|vamos|help) )?(?:me )?(?:ajuda a (?:me )?)?(?:prepar[ae]r?(?: me)?) "
    r"(?:para|pra|for) (?:(?:a|minha|uma|essa|my|the) )?(?:proxima )?(?:entrevista|interview)\b(?P<resto>.{0,60})$")
_COMO_ESTOU = re.compile(
    rf"{_CHAMADO}(?:e )?(?:(?:me diz |me fala )?como (?:eu )?(?:estou|to|ando|vou) (?:indo )?(?:para|pra|nas?|em) (?:a |as |minhas? )?entrevistas?"
    r"|(?:mostra |qual (?:e )?)?(?:a )?(?:minha )?evolucao (?:nas|em|das|de) (?:minhas )?entrevistas?"
    r"|(?:como (?:esta|ta) |qual (?:e )?)?(?:o )?meu (?:progresso|desempenho) (?:nas|em|de|para|pra)(?: a)? entrevistas?"
    r"|quais (?:sao )?(?:os )?meus pontos fracos (?:nas?|em|de|para|pra)(?: a)? entrevistas?"
    r"|how am i doing (?:in|for) (?:the |my )?interviews?)(?: agora| hoje)?$")
# O que pode acompanhar o pedido. Sobrou outra palavra ("com o João", "amanhã"): nao e simulacao.
_QUANTAS = re.compile(r"\b(\d{1,2}|uma?|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|doze|quinze) (?:perguntas?|questoes)\b|\b(\d{1,2}) questions?\b")
_INGLES = re.compile(r"\b(?:em ingles|in english|english)\b")
_BACKEND = re.compile(r"\b(?:back ?end|tecnicas?|technical)\b")
_ACOMPANHA = re.compile(
    r"\b(?:comigo|agora|por favor|simulad[ao]|rapid[ao]|curt[ao]|complet[ao]|junior|pleno|em portugues|de emprego|de trabalho|vagas?|"
    r"por voz|desenvolvedor|dev|developer|with me|now|please|job|de|do|da|dos|das|sobre|e|em|com|para|pra|uma?|a|o|about|on|in|with|and|for)\b")
_AINDA_NAO_E_PEDIDO = re.compile(r"^ de (?:emprego|trabalho)$")

_FIM = r"(?: (?:a|com a|essa|the) (?:entrevista|interview))?(?: (?:por hoje|por aqui|agora|now|friday|senhora))?"
_PARAR = re.compile(rf"(?:friday )?(?:quero |vamos |pode )?(?:para|parar|pare|chega|encerr(?:a|ar|e)|termin(?:a|ar|e)|cancel(?:a|ar)|sai|sair|stop|end|finish|quit){_FIM}"
                    r"|chega de entrevista|that s enough")
_PULAR = re.compile(r"(?:pul[ae]r?|passa|passo|proxima|skip|next)(?: (?:essa|esta|a pergunta|pergunta|para a proxima|this one|question|por favor))*")
_NAO_SEI = re.compile(r"(?:eu )?(?:nao sei|nao sei (?:essa|responder|dizer|te dizer|nao)|nao sei responder essa|sei la|nao lembro|nao faco (?:a minima )?ideia|nao tenho ideia|"
                      r"esqueci|i don t know|i do not know|no idea|i have no idea|not sure)")
_REPETIR = re.compile(r"(?:pode |can you |please )?(?:repete|repetir|repita|repeat)(?: (?:a pergunta|por favor|de novo|that|the question|please))*"
                      r"|(?:qual|como) (?:e |era |foi )?a pergunta(?: mesmo)?|nao (?:entendi|ouvi)(?: a pergunta)?|hein|what was the question"
                      r"|(?:deixa eu|deixe me|me deixa|let me) (?:pensar|think)(?: um pouco)?|(?:so )?um (?:minuto|segundo|momento)|espera(?: ai| um pouco)?|calma|hum+")
_DICA = re.compile(r"(?:me )?(?:da|de|quero|pode dar|pode me dar|preciso de|give me|can i have)?(?: me)? ?(?:uma |um |a )?(?:dica|ajudinha|hint)(?: por favor| please)?|me ajuda(?: nessa)?")
_POR_PARTES = re.compile(r"(?:vou responder |resposta |quero responder )(?:por partes|em partes|longa|com calma)|por partes|long answer")
_TERMINEI = re.compile(r"(?:^|.* )(?:e isso(?: ai)?|(?:e )?so isso|terminei|acabei|that s it|that s all|i m done)$")
_SO_TERMINEI = re.compile(r"(?:pronto|(?:acho que )?e isso(?: ai)?|(?:e )?so isso|terminei|acabei|done|that s it|that s all|i m done)")
# Pedido que nao espera o fim da entrevista. So passa quando nao casa com nenhum ponto da resposta.
_OUTRO_PEDIDO = re.compile(r"^(?:friday |jarvis )?(?:que horas sao|que dia e hoje|(?:me )?lembra de|me lembra|to(?:ca|que) |paus[ae] a|aument[ae] o|abaix[ae] o|diminu\w+ o|"
                           r"volume|abr[ae] o (?:spotify|navegador|youtube)|bloqueia a tela|liga a|desliga a|atende)")


def _pedido(texto: str) -> dict | None:
    """{'acao': iniciar | preparar | evolucao, ...} ou None. Barato: roda em toda mensagem."""
    if len(texto) > 200:
        return None
    t = norm(chamado(texto))
    if "entrevist" not in t and "interview" not in t:
        return None
    if _COMO_ESTOU.match(t):
        return {"acao": "evolucao"}
    if (m := _PREPARAR.match(t)):
        return {"acao": "preparar", **_opcoes(m["resto"])}
    m = _INICIAR.match(t)
    nua = None if m else _SO_NOME.match(t)
    if not (m or nua):
        return None
    resto = (m or nua)["resto"]
    if nua and _AINDA_NAO_E_PEDIDO.match(resto):
        return None
    sobra = _INGLES.sub(" ", _QUANTAS.sub(" ", resto))
    for rx in (_BACKEND, *banco()["_temas"].values(), _ACOMPANHA):
        sobra = rx.sub(" ", sobra)
    if sobra.strip():
        return None
    op = _opcoes(resto)
    if m and re.search(r"\b(?:interview)\b", t):
        op["lingua"] = "en"
    return {"acao": "iniciar", **op}


def _opcoes(resto: str) -> dict:
    from services.lembretes import _valor
    m = _QUANTAS.search(resto)
    n = int(_valor(m[1] or m[2])) if m else 0
    temas = temas_em(_INGLES.sub(" ", resto))
    if not temas and _BACKEND.search(resto):
        temas = [t for t in banco()["temas"] if t != "comportamental"]
    return {"n": min(n, MAXIMO), "temas": temas, "lingua": "en" if _INGLES.search(resto) else "pt"}


# ── Textos nas duas linguas ──────────────────────────────────────────────────

def _t(s: dict, pt: str, en: str) -> str:
    return en if s["lingua"] == "en" else pt


def _texto_pergunta(s: dict) -> str:
    p = achar(s["fila"][s["i"]])
    return _t(s, p["p"], p["en"])


def _rotulos(s: dict, p: dict, quais: list[int]) -> list[str]:
    return [p["pontos"][i][1 if s["lingua"] == "en" else 0] for i in quais]


def _frase(t: str) -> str:
    """Sem a janela, a voz le so tres frases (main.py): cada parte da fala vira uma."""
    return re.sub(r"[.?!:]\s+(\w)", lambda m: "; " + m[1], t.strip())


def _juntar(itens: list[str], e: str) -> str:
    return itens[0] if len(itens) == 1 else f"{', '.join(itens[:-1])} {e} {itens[-1]}"


def _num(x: float) -> str:
    return f"{x:.1f}".replace(".0", "").replace(".", ",")


# ── Comecar ──────────────────────────────────────────────────────────────────

def _comecar(sessao: str, op: dict, abre: str = "", n: int = 0) -> tuple[str, str]:
    fila = memoria.escolher(op["n"] or n or PADRAO, op["temas"])
    if n and not op["temas"]:                         # rodada de preparo: termina com uma comportamental
        if not any(achar(i)["tema"] == "comportamental" for i in fila):
            fila[-1] = memoria.escolher(1, ["comportamental"])[0]
    s = {"fila": fila, "i": 0, "notas": [], "partes": [], "dicas": 0, "longa": False,
         "lingua": op["lingua"], "id": f"{time.time():.3f}"}
    memoria.salvar(sessao, s)
    from services import revisao
    revisao._sessoes.pop(sessao, None)                # as duas pegam toda fala: so uma por vez
    temas = op["temas"]
    nomes = [banco()["temas"][t]["en" if s["lingua"] == "en" else "nome"] for t in temas] if 0 < len(temas) < 4 else []
    q = len(fila)
    sobre = _t(s, f" sobre {_juntar(nomes, 'e')}", f" on {_juntar(nomes, 'and')}") if nomes else ""
    quantas = _t(s, f"{q} pergunta{'s' if q > 1 else ''}", f"{q} question{'s' if q > 1 else ''}")
    so = _t(s, " (é tudo que tenho desse tema)", " (all I have on that)") if q < op["n"] else ""
    pq = _texto_pergunta(s)
    ajuda = _t(s, "Diga “não sei”, “pula”, “repete”, “dá uma dica” ou “para a entrevista”. Resposta longa: diga “por partes” antes e “terminei” no fim.",
               "Say “I don't know”, “skip”, “repeat”, “hint” or “stop the interview”. Long answer: say “long answer” first and “that's it” at the end.")
    cab = abre + _t(s, f"Entrevista{sobre}: {quantas}{so}.", f"Interview{sobre}: {quantas}{so}.")
    return (f"{cab}\n\n**{_t(s, 'Pergunta', 'Question')} 1/{q}:** {pq}\n\n_{ajuda}_",
            f"{_frase(cab)} {_t(s, 'Primeira', 'First')}: {_frase(pq)}")


def _marcada() -> tuple[str, float] | None:
    """A proxima entrevista nos lembretes do Senhor."""
    from services import lembretes
    agora = time.time()
    proximas = [(q, t) for t, q, dias in lembretes._ativos()
                if not dias and q > agora - 600 and re.search(r"\bentrevista\b", norm(t)) and not re.search(r"\b(?:estud|trein|revis)", norm(t))]
    return (min(proximas)[1], min(proximas)[0]) if proximas else None


def _preparar(sessao: str, op: dict) -> tuple[str, str]:
    from services import lembretes
    m = _marcada()
    if not m:
        return _comecar(sessao, op, "Não achei entrevista marcada nos seus lembretes, senhor, mas vamos treinar. ", CURTA)
    texto, quando = m
    if not op["temas"]:
        op = {**op, "temas": temas_em(norm(texto))}
    return _comecar(sessao, op, f"Achei na agenda “{texto}”, {lembretes._falar_quando(quando)}. Rodada curta, pelos pontos fracos. ", CURTA)


# ── Responder ────────────────────────────────────────────────────────────────

_ELOGIO = re.compile(r"\b(?:excelente|perfeit\w+|otim[ao]|correta|muito bem|impecavel|completa|excellent|perfect|great|correct)\b")
_CRITICA = re.compile(r"\b(?:errad\w+|incorret\w+|equivocad\w+|wrong|incorrect)\b")


def _comentario(s: dict, p: dict, resposta: str, c: Correcao) -> str:
    """Uma ou duas frases do modelo local; "" se ele falhar ou contradisser a nota."""
    lingua = _t(s, "português do Brasil", "English")
    dados = (f"Pergunta: {_t(s, p['p'], p['en'])}\nResposta certa: {_t(s, p['r'], p['r_en'])}\nResposta do candidato: {resposta[:1200]}\n"
             f"Acertou: {'; '.join(_rotulos(s, p, c.acertos)) or 'nada'}\nFaltou: {'; '.join(_rotulos(s, p, c.faltas)) or 'nada'}\n"
             f"Erros: {'; '.join(_t(s, *e) for e in c.erros) or 'nenhum'}")
    try:
        r = extras.local([
            {"role": "system", "content": f"Você treina um candidato a backend. Escreva em {lingua}, em no máximo 2 frases curtas, como ele pode melhorar a "
             "resposta: clareza, ordem ou um exemplo. Baseie-se só nos dados. Não dê nota, não repita a resposta certa e não elogie o que faltou."},
            {"role": "user", "content": dados}], num_predict=120, tempo=COMENTARIO_S)
    except Exception as e:
        log.info("[ENTREVISTA] sem comentario do modelo: %s", type(e).__name__)
        return ""
    r = " ".join(re.split(r"(?<=[.!?])\s+", " ".join(r.split()))[:2])
    t = norm(r)
    contradiz = (c.nota < 5 and _ELOGIO.search(t)) or (c.nota >= 8 and _CRITICA.search(t))
    if not 15 < len(r) <= 400 or contradiz or re.search(r"\b(?:nota|score|grade)\b|\b\d+ (?:de|of) 10\b", t) or re.search(r"[\u3040-\u9fff]", r):
        return ""
    return r


def _avaliar(s: dict, p: dict, resposta: str, c: Correcao) -> tuple[str, str]:
    """(card, fala) do veredito, sem a proxima pergunta."""
    certo, falta = _rotulos(s, p, c.acertos), _rotulos(s, p, c.faltas)
    if c.erros:
        abre = _t(s, "Isso está errado, senhor: ", "That is wrong: ") + "; ".join(_t(s, *e) for e in c.erros)
    elif c.nota >= 8:
        abre = _t(s, "Boa resposta, senhor", "Good answer")
    elif c.nota >= 5:
        abre = _t(s, "Resposta incompleta, senhor", "Incomplete answer")
    elif c.acertos:
        abre = _t(s, "Resposta fraca, senhor", "Weak answer")
    else:
        abre = _t(s, "Não valeu, senhor: não reconheci nenhum dos pontos esperados", "That does not count: I found none of the expected points")
    modelo = _t(s, p["r"], p["r_en"])
    linhas = [f"**{_t(s, 'Nota', 'Score')} {c.nota}/10.** {abre}."]
    if certo:
        linhas.append(f"- {_t(s, 'Acertou', 'Got right')}: {'; '.join(certo)}")
    if falta:
        linhas.append(f"- {_t(s, 'Faltou', 'Missing')}: {'; '.join(falta)}")
    if s["dicas"]:
        linhas.append(_t(s, "- O que dei como dica não contou na nota", "- Points given as hints did not count"))
    linhas.append(f"- {_t(s, 'Resposta-modelo', 'Model answer')}: {modelo}")
    if p["tema"] == "comportamental":
        linhas.append(_t(s, "- Aqui a nota mede só a estrutura da sua história, não o conteúdo", "- Here the score only measures the structure of your story"))
    if (dica := _comentario(s, p, resposta, c)):
        linhas.append(f"- {_t(s, 'Para melhorar', 'To improve')}: {dica}")
    fala = f"{_t(s, 'Nota', 'Score')} {c.nota}; {_frase(abre)}"
    if certo and c.nota < 8:
        fala += _t(s, "; acertou ", "; you got right ") + _frase(_juntar(certo, _t(s, "e", "and")))
    if falta:
        fala += _t(s, "; faltou ", "; missing ") + _frase(_juntar(falta, _t(s, "e", "and")))
    fala += "."
    if c.nota < 8:
        fala += " " + _t(s, "O ideal: ", "Ideally: ") + _frase(modelo)
    return "\n".join(linhas), fala


def _seguir(sessao: str, s: dict, nota: int | None, card: str, fala: str) -> tuple[str, str]:
    """Guarda a nota e vai para a proxima pergunta ou para o resultado."""
    p = achar(s["fila"][s["i"]])
    memoria.anotar(s["id"], p, nota)
    s["notas"].append([p["id"], nota])
    s.update(i=s["i"] + 1, partes=[], dicas=0, longa=False)
    if s["i"] >= len(s["fila"]):
        memoria.fechar(sessao)
        _marcar_fim(s)
        c2, f2 = _resultado(s)
        return f"{card}\n\n{c2}", f"{fala} {f2}"
    memoria.salvar(sessao, s)
    pq = _texto_pergunta(s)
    return (f"{card}\n\n**{_t(s, 'Pergunta', 'Question')} {s['i'] + 1}/{len(s['fila'])}:** {pq}",
            f"{fala} {_t(s, 'Próxima', 'Next')}: {_frase(pq)}")


def _resultado(s: dict) -> tuple[str, str]:
    valem = [(i, n) for i, n in s["notas"] if n is not None]
    if not valem:
        return (_t(s, "Entrevista encerrada, senhor. Nenhuma pergunta respondida, então não há nota.",
                   "Interview over. No question answered, so there is no score."),) * 2
    media = sum(n for _, n in valem) / len(valem)
    fracos = [achar(i) for i, n in sorted(s["notas"], key=lambda x: -1 if x[1] is None else x[1]) if n is None or n < memoria.BOA][:3]
    chave = "en" if s["lingua"] == "en" else "nome"
    temas = banco()["temas"]
    linhas = [_t(s, f"**Fim da entrevista. Nota geral: {_num(media)}/10** ({len(valem)} respondidas)",
                 f"**Interview over. Overall score: {media:.1f}/10** ({len(valem)} answered)")]
    puladas = len(s["notas"]) - len(valem)
    if puladas:
        linhas.append(_t(s, f"Puladas: {puladas}, fora da média.", f"Skipped: {puladas}, not in the average."))
    if not fracos:
        linhas.append(_t(s, "Nenhum ponto fraco nesta rodada.", "No weak points this time."))
        fala = _t(s, f"Fim da entrevista; nota geral {_num(media)}, sem ponto fraco nesta rodada.", f"Interview over; overall score {media:.1f}, no weak points.")
        return "\n\n".join(linhas), fala
    estudar = list(dict.fromkeys(temas[p["tema"]][_t(s, "estudar", "estudar_en")] for p in fracos))
    linhas.append(f"**{_t(s, 'Pontos fracos', 'Weak points')}**\n" + "\n".join(f"- {temas[p['tema']][chave]}: {_t(s, p['p'], p['en'])}" for p in fracos))
    linhas.append(f"**{_t(s, 'O que estudar', 'What to study')}**\n" + "\n".join(f"- {e}" for e in estudar))
    linhas.append(_t(s, "Essas perguntas voltam primeiro na próxima entrevista.", "These questions come back first next time."))
    nomes = _juntar(list(dict.fromkeys(temas[p["tema"]][chave] for p in fracos)), _t(s, "e", "and"))
    return "\n\n".join(linhas), _t(s, f"Fim da entrevista; nota geral {_num(media)}, e o que mais pede estudo é {nomes}.",
                                   f"Interview over; overall score {media:.1f}, and you should study {nomes}.")


def _comando(sessao: str, s: dict, t: str) -> tuple[str, str] | None:
    p = achar(s["fila"][s["i"]])
    if _PARAR.fullmatch(t):
        memoria.fechar(sessao)
        _marcar_fim(s)
        return _resultado(s)
    if _PULAR.fullmatch(t):
        aviso = _t(s, "Pulei; ela volta na próxima entrevista.", "Skipped; it comes back next time.")
        return _seguir(sessao, s, None, aviso, aviso)
    if _NAO_SEI.fullmatch(t):
        modelo = _t(s, p["r"], p["r_en"])
        return _seguir(sessao, s, 0, _t(s, f"**Nota 0/10.** Tudo bem não saber, senhor. Resposta-modelo: {modelo}", f"**Score 0/10.** Fair enough. Model answer: {modelo}"),
                       _t(s, "Nota 0; a resposta é: ", "Score 0; the answer is: ") + _frase(modelo))
    pq = _texto_pergunta(s)
    if _DICA.fullmatch(t):
        if s["dicas"] >= len(p["pontos"]) - 1:
            aviso = _t(s, "Não tenho mais dicas para esta.", "No more hints for this one.")
        else:
            aviso = _t(s, "Um dos pontos é: ", "One of the points is: ") + _rotulos(s, p, [s["dicas"]])[0] + _t(s, " (não conta mais na nota).", " (no longer counts).")
            s["dicas"] += 1
        memoria.salvar(sessao, s)
        return f"{aviso}\n\n{pq}", f"{_frase(aviso)} {_frase(pq)}"
    if _POR_PARTES.fullmatch(t):
        s["longa"] = True
        memoria.salvar(sessao, s)
        return (_t(s, "Pode falar com calma, senhor. Diga “terminei” no fim. Por onde começa?", "Take your time. Say “that's it” at the end. Where do you start?"),) * 2
    memoria.salvar(sessao, s)                         # repete, "deixa eu pensar": renova os 30 minutos
    return pq, pq


def _e_comando(t: str) -> bool:
    return any(rx.fullmatch(t) for rx in (_PARAR, _PULAR, _NAO_SEI, _DICA, _REPETIR, _POR_PARTES))


def _espera_mais(s: dict, texto: str) -> bool:
    """A resposta parou no meio (pausa da fala) ou esta sendo dada por partes."""
    from voice_v2.escuta_local import incompleta
    t = norm(texto)
    return not _TERMINEI.match(t) if s["longa"] else len(t.split()) > 2 and incompleta(texto)


def _evolucao() -> tuple[str, str]:
    feitas = memoria.entrevistas()
    if not feitas:
        return ("O senhor ainda não respondeu nenhuma entrevista comigo. Quer começar uma? Diga “faz uma entrevista comigo”.",
                "O senhor ainda não fez nenhuma entrevista comigo. É só dizer: faz uma entrevista comigo.")
    ult = feitas[-5:]
    medias = sorted(memoria.medias().items(), key=lambda x: x[1])
    nome = lambda t: banco()["temas"][t]["nome"]
    agora = ult[-1][1]
    tendencia = ""
    if len(feitas) > 1:
        antes = sum(m for _, m, _ in ult[:-1]) / len(ult[:-1])
        tendencia = ("subiu" if agora - antes >= 0.5 else "caiu" if antes - agora >= 0.5 else "ficou estável") + f" (antes, média {_num(antes)})"
    linhas = [f"**Entrevistas feitas: {len(feitas)}.** Última nota: {_num(agora)}/10{', ' + tendencia if tendencia else ''}.",
              "**Últimas**\n" + "\n".join(f"- {time.strftime('%d/%m', time.localtime(q))}: {_num(m)} ({n} pergunta{'s' if n > 1 else ''})" for q, m, n in ult),
              "**Por tema, do mais fraco ao mais forte**\n" + "\n".join(f"- {nome(t)}: {_num(m)}" for t, m in medias)]
    faltam = [nome(t) for t in banco()["temas"] if t not in dict(medias)]
    if faltam:
        linhas.append(f"Ainda não treinou: {', '.join(faltam)}.")
    fala = f"Última nota {_num(agora)} em {len(feitas)} entrevista{'s' if len(feitas) > 1 else ''}"
    fala += f"; {tendencia.split(' (')[0]}." if tendencia else "."
    if medias[0][1] < memoria.BOA:
        fala += f" O ponto mais fraco é {nome(medias[0][0])}."
    return "\n\n".join(linhas), fala


# ── Ganchos ──────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str | None:
    if (sessao or "").startswith("prova-"):
        return None
    s = memoria.aberta(sessao)
    if not s:
        return None
    from services.chat_service import _raw_query
    texto = re.sub(r"^\W*(?:(?:ei|ok|oi|hey)\W+)?(?:friday|jarvis)\b\W*", "", _raw_query(pergunta), flags=re.I).strip()
    t = norm(texto)
    if not t:
        return None
    pedido = _pedido(texto)
    if pedido and pedido["acao"] != "evolucao":
        return None                                   # recomecar: direto() resolve
    p = achar(s["fila"][s["i"]])
    if not s["partes"] and len(t.split()) <= 12 and _OUTRO_PEDIDO.match(t) and not corrigir(p, texto).acertos:
        return None                                   # "que horas são?" no meio: responde e a entrevista continua
    guardar = _COMANDO if pedido or _e_comando(t) or (not _SO_TERMINEI.fullmatch(t) and _espera_mais(s, texto)) else _RESPOSTA
    with _trava:
        _recebidas[sessao, guardar] = texto
    return guardar


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if (sessao or "").startswith("prova-"):
        return None
    if pergunta == _COMANDO:
        with _trava:
            texto, s = _recebidas.pop((sessao, _COMANDO), ""), memoria.aberta(sessao)
            if not (texto and s):
                return None
            if _pedido(texto):
                return _evolucao()
            if _e_comando(norm(texto)):
                return _comando(sessao, s, norm(texto))
            s["partes"].append(texto)
            memoria.salvar(sessao, s)
        return (_t(s, "Estou ouvindo. E o que mais, senhor?", "I'm listening. What else?"),) * 2
    pedido = _pedido(pergunta)
    if not pedido:
        return None
    if pedido["acao"] == "evolucao":
        return _evolucao()
    with _trava:
        return _preparar(sessao, pedido) if pedido["acao"] == "preparar" else _comecar(sessao, pedido)


def serve(pergunta: str, sessao: str) -> bool:
    return pergunta == _RESPOSTA and (sessao, _RESPOSTA) in _recebidas


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if not serve(pergunta, sessao):
        return None
    with _trava:
        texto, s = _recebidas.pop((sessao, _RESPOSTA)), memoria.aberta(sessao)
    if not s:
        return None
    s = {**s, "notas": list(s["notas"]), "partes": list(s["partes"])}
    resposta = " ".join([*s["partes"], *([] if _SO_TERMINEI.fullmatch(norm(texto)) and s["partes"] else [texto])])
    p = achar(s["fila"][s["i"]])
    c = corrigir(p, resposta, s["dicas"])
    card, fala = _avaliar(s, p, resposta, c)          # fora da trava: o modelo pode demorar
    with _trava:
        atual = memoria.aberta(sessao)
        if not atual or (atual["id"], atual["i"]) != (s["id"], s["i"]):
            return card, fala                         # encerrou ou pulou enquanto eu corrigia
        return _seguir(sessao, s, c.nota, card, fala)


# ── Voz em ingles ────────────────────────────────────────────────────────────

_ingles_ate = 0.0
_fala_em_ingles: contextvars.ContextVar[bool] = contextvars.ContextVar("entrevista_em_ingles", default=False)
_PALAVRAS_EN = frozenset("the a an is are what how why when you your do does did of to in and it that for with was not first next score missing ideally question interview i".split())
_PALAVRAS_PT = frozenset("o os as um uma de do da que e é no na em para com não por se senhor você sua seu ao dos das está às foi".split())


def _marcar_fim(s: dict) -> None:
    global _ingles_ate
    if s["lingua"] == "en":
        _ingles_ate = time.time() + 90                # o resultado final ainda sera falado


def ao_falar(texto: str) -> str:
    """So observa: o aviso em portugues no meio da entrevista em ingles segue na voz normal."""
    agora = time.time()
    em_ingles = agora < _ingles_ate or any(s["lingua"] == "en" and agora - s["ts"] < memoria.EXPIRA_S for s in memoria.abertas().values())
    if em_ingles:
        ps = re.findall(r"\w+", texto.lower())
        em_ingles = sum(p in _PALAVRAS_EN for p in ps) >= sum(p in _PALAVRAS_PT for p in ps) and not re.search(r"[ãõçáéíóúâêô]", texto.lower())
    _fala_em_ingles.set(em_ingles)
    return texto


def voz(perfil: dict) -> dict:
    return {**perfil, "voice": "en-US-AriaNeural", "rate": "+0%", "pitch": "+0Hz"} if _fala_em_ingles.get() else perfil


def escuta(sessao: str | None = None) -> dict | None:
    """Para quem ouve: com pergunta no ar, a lingua do Whisper e a pausa (s) que encerra a resposta."""
    vivas = [s for k, s in memoria.abertas().items() if sessao in (None, k) and time.time() - s["ts"] < memoria.EXPIRA_S]
    return {"idioma": max(vivas, key=lambda s: s["ts"])["lingua"], "pausa": 2.5} if vivas else None
