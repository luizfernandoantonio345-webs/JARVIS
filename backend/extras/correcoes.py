"""Aprender com correcoes: o pedido que ela entendeu errado vira regra.

    "não era pra tocar música, era pra abrir o VS Code"
    "quando eu falo 'bota pra rodar' é abrir o VS Code"

A regra mora junto dos atalhos (services/habilidades.py, origem "correcao"):
frase -> pedido certo. O pedido segue pelo caminho normal, com as mesmas
confirmacoes: corrigir nao da poder novo. Resposta errada ("o certo é ...")
continua em services/conhecimento.py; aqui se lista, esquece e desfaz os dois.

Vale para a mesma frase e o que nao muda o pedido (forma(): nome, "por favor",
artigo, bota/botar). Frase so parecida nunca casa. Toda regra e um caso da
prova da noite (conferir(), chamado por services/prova_noturna.py).
"""
from __future__ import annotations

import re
from typing import NamedTuple

from services import caderno, conhecimento, habilidades
from services.conhecimento import forma

NOME = "correcoes"
MAX_REGRAS = 500
MAX_FRASE = 200
_PROVA = "prova-"


def ligado() -> bool:
    return conhecimento.ligado()


# ── Entender a correcao ──────────────────────────────────────────────────────

_CHAMADO = r"^\s*(?:(?:ei|ok|oi|hey)\s+)?(?:(?:friday|jarvis)\b[\s,.:!-]*)?"
# "não" so com pontuacao: "não era pra abrir" sozinho NAO e "era pra abrir"
_ANTES = (r"(?:(?:n[aã]o\s*[,.;:!]|(?:errado|errou|voc[eê] errou|isso (?:est[aá]|t[aá]) errado|nada disso|"
          r"n[aã]o foi isso(?: que eu pedi)?)\b)[\s,.;:!-]*)?")
_PARA = r"(?:pra|para|pro)"
_ERA = r"(?:era|é|eh|foi)"

_NAO_ERA = re.compile(
    rf"{_CHAMADO}{_ANTES}n[aã]o\s+(?P<tempo>{_ERA})\s+(?:{_PARA}\s+)?(?P<x>.{{2,100}}?)[\s,.;:!-]+"
    rf"(?:(?:mas\s+)?{_ERA}\s+(?:sim\s+)?|(?:e|mas)\s+sim\s+)(?:{_PARA}\s+)?(?P<y>.{{3,}})$", re.I)
_ERA_PARA = re.compile(
    rf"{_CHAMADO}{_ANTES}(?:era\s+{_PARA}|(?:eu\s+)?(?:quis|queria)\s+dizer|eu\s+(?:pedi|mandei|falei)\s+{_PARA})[\s:,]+"
    r"(?P<y>.{3,})$", re.I)
_CERTO = re.compile(
    rf"{_CHAMADO}(?:o\s+(?:certo|correto)\s+(?:é|e|era)|na\s+verdade|corrigindo)[\s:,-]*(?:era\s+)?(?:{_PARA}\s+)?(?P<y>.{{3,}})$", re.I)
_QUANDO = re.compile(
    rf"{_CHAMADO}(?:quando|sempre que|toda vez que|se)\s+eu\s+(?:falo|falar|digo|disser|pe[cç]o|pedir|mando|mandar|escrevo|escrever)\s+"
    r"(?:[\"'“‘](?P<x>[^\"”’]{2,120}?)[\"'”’][\s,]*(?:é|eh|e|eu\s+quero(?:\s+dizer)?|quer\s+dizer|significa)"
    r"|(?P<x2>.{2,120}?)[\s,]+(?:é|eh|eu\s+quero(?:\s+dizer)?|quer\s+dizer|significa))"
    rf"\s+(?:{_PARA}\s+)?(?P<y>.{{3,}})$", re.I)
_CORTE = re.compile(r"\b(?:mas|porque|por que|s[oó] que)\b", re.I)
# pedido de conversa ("era pra explicar o que é Docker") so com um destes verbos
_VERBO_FALA = re.compile(r"^(?:me\s+)?(?:explicar?|dizer|falar|responder|mostrar|contar|resumir|traduzir|escrever|calcular|"
                         r"pesquisar?|listar|ensinar)\b", re.I)


class Lida(NamedTuple):
    tipo: str               # nao_era | era | certo | quando
    frase: str              # so em "quando": a frase que o Senhor fala
    pedido: str
    passado: bool = True


def _limpar(t: str) -> str:
    t = re.sub(r"[\s,]+(?:viu|t[aá]|ok|por favor|friday|jarvis|entendeu)\s*[.!?]*$", "", t.strip(), flags=re.I)
    t = re.sub(r"^(?:voc[eê]|vc|mim)\s+", "", t.strip(" \"'“”‘’.!,;:"), flags=re.I)
    return t.strip()


def ler(texto: str) -> Lida | None:
    """O que a frase corrige; None se nao tem forma de correcao."""
    if not texto or len(texto) > 400 or "\n" in texto.strip():
        return None
    if (m := _NAO_ERA.match(texto)):
        lida = Lida("nao_era", "", _limpar(m["y"]), m["tempo"].lower() == "era")
    elif (m := _ERA_PARA.match(texto)):
        lida = Lida("era", "", _limpar(m["y"]))
    elif (m := _CERTO.match(texto)):
        lida = Lida("certo", "", _limpar(m["y"]))
    elif (m := _QUANDO.match(texto)):
        lida = Lida("quando", _limpar(m["x"] or m["x2"]), _limpar(m["y"]))
    else:
        return None
    if len(lida.pedido) < 3 or re.match(r"eu\b", lida.pedido, re.I) or _CORTE.search(lida.pedido):
        return None                              # "era pra eu ter estudado", "era pra tocar, mas choveu"
    return lida


# ── "era pra criar lembrete": o resto do pedido esta na frase errada ─────────

_INICIO = re.compile(
    r"^(?:(?:me|pode|por favor|quero|preciso|n[aã]o (?:me )?deixa(?: eu)?)\s+)*"
    r"(?:(?:toca|tocar|bota|botar|coloca|colocar|p[oõ]e|abre|abrir|cria|criar|marca|marcar|anota|anotar|agenda|agendar|avisa|avisar|"
    r"lembra|lembrar|lembrete|esquecer|pesquisa|pesquisar|procura|procurar|busca|buscar|adiciona|adicionar)\b\s*)"
    r"(?:(?:a[ií]|pra mim|um|uma|o|a|lembrete|alarme|tarefa|m[uú]sica|que|de|do|da|pra|para)\s+)*", re.I)
_TEMPO = r"(?:amanh[aã]|hoje|depois de amanh[aã]|[aà]s? \d|em \w+ (?:min|hora)|daqui|dia \d|segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo|tod[ao])"
_FAZER = r"(?:me )?(?:criar?|marcar?|fazer|colocar?|botar?|p[oô]r|adicionar?|anotar?)"
_GENERICOS = (
    (re.compile(rf"^(?:{_FAZER} (?:um |o )?(?:lembrete|alarme)|(?:me )?(?:lembrar|avisar))(?: (?:disso|isso|pra isso))?(?P<t> {_TEMPO}.*)?$", re.I),
     "me lembra de {r}{t}"),
    (re.compile(rf"^{_FAZER} (?:como |uma |a |nas? |na lista de )?tarefas?$", re.I), "adiciona a tarefa {r}"),
    (re.compile(r"^(?:pesquisar?|procurar?|buscar?)(?: isso)?(?: na internet)?$", re.I), "pesquisa {r} na internet"),
    (re.compile(r"^(?:tocar?|p[oô]r|botar?|colocar?)(?: (?:uma |a )?m[uú]sica)?(?P<t> no (?:youtube|spotify))?$", re.I), "toca {r}{t}"),
    (re.compile(r"^abrir?(?: o)?(?: (?:app|aplicativo|programa|site))?$", re.I), "abre {r}"),
)


def completar(pedido: str, frase: str) -> str:
    """"criar lembrete" + "anota aí comprar pão às 18h" -> "me lembra de comprar pão às 18h"."""
    for rx, molde in _GENERICOS:
        m = rx.match(pedido)
        if not m:
            continue
        limpa = re.sub(_CHAMADO, "", frase, flags=re.I).strip(" .!?,")
        resto = _INICIO.sub("", limpa, count=1).strip()
        resto = re.sub(r"\s+n[oa] (?:spotify|youtube)$", "", resto, flags=re.I) if molde.startswith("toca") else resto
        if len(resto) < 2:
            return pedido
        novo = molde.format(r=resto, t=m.groupdict().get("t") or "")
        return pedido if forma(novo) == forma(frase) else novo
    # "era pra dizer que horas são": o pedido e a pergunta
    so_pergunta = re.sub(r"^(?:me\s+)?(?:dizer|falar|responder|mostrar|contar)\s+(?=(?:que|qual|quais|quanto|quando|onde|como|quem|a|o|as|os|minha|meus?)\b)",
                     "", pedido, flags=re.I)
    return so_pergunta if so_pergunta != pedido and (re.match(r"qu|onde|como", so_pergunta, re.I) or conhecimento.rota(so_pergunta) != "conversa") else pedido


# ── Regras ───────────────────────────────────────────────────────────────────

def _conn():
    c = habilidades._conn()
    c.execute("CREATE TABLE IF NOT EXISTS correcoes_prova (id INTEGER PRIMARY KEY, rota TEXT NOT NULL)")
    return c


def regras() -> list[tuple[int, str, str, str]]:
    """(id, frase, pedido, origem) das regras ativas, da mais nova para a mais antiga."""
    c = _conn()
    try:
        return c.execute("SELECT id, fala, alvo, origem FROM habilidades WHERE ativo = 1 AND origem != 'sugestao' "
                         "ORDER BY id DESC").fetchall()
    finally:
        c.close()


def regra_para(texto: str) -> tuple[int, str] | None:
    f = forma(texto) if texto and len(texto) <= MAX_FRASE else ""
    return next(((i, alvo) for i, fala, alvo, _ in regras() if forma(fala) == f), None) if f else None


# palavra solta que e resposta ou comando de controle: vira-la em outra coisa quebraria a conversa
_RESERVADAS = {forma(x) for x in ("sim", "não", "ok", "pode", "isso", "isso mesmo", "claro", "cancela", "deixa", "esquece", "para", "pare",
                                  "desfaz", "desfazer", "oi", "olá", "obrigado", "valeu", "continua", "modo dono")}


def _nao_guarda(frase: str) -> str:
    """Por que esta frase nao pode virar regra ("" = pode)."""
    if len(frase) > MAX_FRASE:
        return "a frase é longa demais"
    if not forma(frase) or forma(frase) in _RESERVADAS or caderno._ERRADO.fullmatch(caderno._norm(frase)) \
            or caderno._APROVADO.fullmatch(caderno._norm(frase)):
        return f"“{frase}” serve para muita coisa"
    return ""


def guardar(frase: str, pedido: str):
    """Grava a regra e devolve a funcao que a desfaz; None se nao ha o que gravar."""
    f, p = forma(frase), forma(pedido)
    if not f or f == p:
        return None
    # sai a versao antiga desta frase e a regra que mudaria o proprio pedido (A->B e B->A)
    velhas = [i for i, fala, _, _ in regras() if forma(fala) in (f, p)]
    conhecimento.mudar_ativos("habilidades", [], velhas)
    if not habilidades.ensinar(frase, pedido, "correcao"):
        conhecimento.mudar_ativos("habilidades", velhas, [])
        return None
    c = _conn()
    try:
        nova = c.execute("SELECT MAX(id) FROM habilidades").fetchone()[0]
        c.execute("INSERT OR REPLACE INTO correcoes_prova VALUES (?, ?)", (nova, conhecimento.rota(pedido)))
        c.execute("UPDATE habilidades SET ativo = 0 WHERE id IN (SELECT id FROM habilidades WHERE ativo = 1 "
                  "AND origem = 'correcao' ORDER BY id DESC LIMIT -1 OFFSET ?)", (MAX_REGRAS,))
        c.commit()
    finally:
        c.close()
    return lambda: conhecimento.mudar_ativos("habilidades", velhas, [nova])


# ── Aprender e fazer na hora ─────────────────────────────────────────────────

_corrigida: dict[str, str] = {}      # sessao -> frase corrigida por ultimo ("não, era pra X" de novo)
SEM_SENHA = "Não guardo senhas nem dados de cartão, senhor. Use um gerenciador de senhas."


def _vale(lida: Lida, rota: str, ult: dict | None) -> bool:
    """E correcao mesmo, ou so conversa com as mesmas palavras?"""
    conhecido = rota != "conversa"
    if lida.tipo == "quando":
        return conhecido or bool(_VERBO_FALA.match(lida.pedido))
    if not ult:
        return False
    if lida.tipo == "certo":
        return ult["resultado"] == "errado" and conhecido
    mexeu = ult["caminho"] in conhecimento.DE_COMANDO or ult["resultado"] in caderno.FALHAS
    if mexeu:
        return conhecido or bool(_VERBO_FALA.match(lida.pedido))
    return lida.tipo == "nao_era" and conhecido and lida.passado


def _corrigir(lida: Lida, sessao: str) -> tuple[str, str] | None:
    ult = caderno.ultima(sessao)
    frase = lida.frase
    if ult and ler(ult["pergunta"]) and not regra_para(ult["pergunta"]):
        ult = {**ult, "pergunta": _corrigida.get(sessao, "")}      # corrigindo a correcao
    if lida.tipo != "quando":
        from services.chat_service import _raw_query
        frase = re.sub(_CHAMADO, "", _raw_query(ult["pergunta"]), flags=re.I).strip() if ult else ""
        if not frase:
            return None
    if caderno.tem_segredo(f"{frase} {lida.pedido}") or conhecimento._SIGILO.search(f"{frase} {lida.pedido}"):
        return (SEM_SENHA, SEM_SENHA) if _vale(lida, conhecimento.rota(lida.pedido), ult) else None
    if not _vale(lida, conhecimento.rota(lida.pedido), ult):
        return None
    pedido = completar(lida.pedido, frase)
    if sessao.startswith(_PROVA):
        return (f"(simulado) “{frase}” seria “{pedido}”.",) * 2

    motivo = _nao_guarda(frase)
    voltar = None if motivo else guardar(frase, pedido)
    if voltar:
        cab = fala = f"Aprendido, senhor: “{frase}” é “{pedido}”."
    elif motivo:
        cab = fala = f"Certo, senhor: “{pedido}”. Só desta vez, porque {motivo}."
    else:
        cab = fala = f"“{pedido}” já é o que eu entendo por essa frase, senhor. Vou tentar de novo."
    ja_dita = lida.tipo != "quando" or bool(ult and forma(ult["pergunta"]) == forma(frase))
    if ult and ja_dita:
        caderno.marcar(ult["id"], "errado")
    _corrigida[sessao] = frase
    conhecimento._trava_pendente.pop(sessao, None)

    from services import chat_service as cs, command_agent as ca
    antes = ca._DESFAZER
    if ja_dita:
        r = cs.coletar(cs.responder(pedido, sessao))
        feito = r["response"] or "Não consegui fazer isso agora, senhor."
        cab, fala = f"{cab}\n\n{feito}", f"{fala} {r['fala'] or feito}"
    if voltar:
        def _desfazer() -> str:
            voltar()
            txt = f"Desfeito, senhor: “{frase}” não é mais “{pedido}”."
            if ca._DESFAZER is not None and ca._DESFAZER is not antes:    # o pedido feito junto tambem volta
                txt += f" {ca.executar({'intent': 'desfazer'})}"
            return txt
        conhecimento.voltas[sessao] = _desfazer
    return cab, fala


# ── Listar, esquecer, desfazer ───────────────────────────────────────────────

_LISTAR = re.compile(
    r"(?:me (?:diz|fala|mostra) )?(?:(?:o que|quais coisas) (?:(?:voce|vc) (?:ja )?(?:aprendeu|aprende)(?: (?:comigo|de mim|ate agora))?|eu (?:ja )?te ensinei)"
    r"|(?:quais|que) correcoes (?:(?:voce|vc) )?(?:ja )?(?:aprendeu|tem|sabe|guardou)|(?:lista|listar|mostra|ver) (?:as )?(?:minhas )?correcoes)")
_ESQ = r"(?:esquece|esqueca|esquecer|apaga|apagar|remove|remover|tira)"
_ESQUECER_ULTIMA = re.compile(rf"{_ESQ} (?:essa|esta|a ultima|a) correcao")
_ESQUECER_SOBRE = re.compile(
    rf"{_ESQ} (?:(?:tudo )?(?:o )?que (?:(?:voce|vc) )?(?:aprendeu|eu te ensinei|te ensinei)|(?:a|as) correc(?:ao|oes))(?: comigo)?"
    r"(?: (?:sobre|de|do|da|dos|das) (?P<x>.+))?")
_DESFAZ = re.compile(r"(?:desfaz|desfazer|desfaca|anula|cancela|volta como (?:estava|tava))(?: (?:isso|(?:essa|a) correcao|o que (?:voce )?aprendeu))?")


def _itens() -> list[dict]:
    """Tudo que ela aprendeu com o Senhor, do mais novo para o mais antigo."""
    c = _conn()
    try:
        r = [{"tabela": "habilidades", "id": i, "ts": ts, "de": f, "para": a, "origem": o} for i, ts, f, a, o in c.execute(
            "SELECT id, ts, fala, alvo, origem FROM habilidades WHERE ativo = 1 AND origem != 'sugestao'")]
        conhecimento._conn().close()             # garante a tabela
        r += [{"tabela": "conhecimento", "id": i, "ts": ts, "de": p, "para": a, "origem": o} for i, ts, p, a, o in c.execute(
            "SELECT id, ts, pergunta, resposta, origem FROM conhecimento WHERE ativo = 1")]
    finally:
        c.close()
    return sorted(r, key=lambda x: -x["ts"])


def _listar() -> tuple[str, str]:
    itens = [x for x in _itens() if not x["origem"].startswith("claude")]
    if not itens:
        t = ("Ainda não aprendi nada com o senhor. Quando eu entender errado, diga, por exemplo: "
             "não era pra tocar música, era pra criar um lembrete.")
        return t, t
    pedidos = [x for x in itens if x["tabela"] == "habilidades"]
    respostas = [x for x in itens if x["tabela"] == "conhecimento"]
    partes, resumo = [], []
    for titulo, um, lista, seta in (("Pedidos", "pedido", pedidos, "é"), ("Respostas", "resposta", respostas, "→")):
        if lista:
            partes.append(f"{titulo} ({len(lista)}):\n" + "\n".join(f"- “{x['de'][:80]}” {seta} {x['para'][:120]}" for x in lista[:15])
                          + (f"\n- e mais {len(lista) - 15}" if len(lista) > 15 else ""))
            resumo.append(f"{len(lista)} {um}{'s' if len(lista) > 1 else ''}")
    x = itens[0]
    return "\n\n".join(partes), f"Aprendi {' e '.join(resumo)}, senhor. A última: “{x['de'][:60]}” é {x['para'][:80]}."


def _tirar(itens: list[dict], sessao: str) -> tuple[str, str]:
    por = {t: [x["id"] for x in itens if x["tabela"] == t] for t in ("habilidades", "conhecimento")}
    for t, ids in por.items():
        conhecimento.mudar_ativos(t, [], ids)

    def _voltar() -> str:
        for t, ids in por.items():
            conhecimento.mudar_ativos(t, ids, [])
        return "Desfeito, senhor: voltei a usar o que tinha esquecido."
    conhecimento.voltas[sessao] = _voltar
    linhas = "\n".join(f"- “{x['de'][:80]}” → {x['para'][:80]}" for x in itens[:15])
    fala = f"Esqueci que “{itens[0]['de'][:60]}” é {itens[0]['para'][:80]}, senhor." if len(itens) == 1 else f"Esqueci {len(itens)} coisas, senhor."
    return (fala if len(itens) == 1 else f"{fala}\n{linhas}"), fala


def _palavras(t: str) -> set[str]:
    return set(conhecimento.chave(t).split())


def _controle(t: str, sessao: str) -> tuple[str, str] | None:
    if _DESFAZ.fullmatch(t):
        voltar = conhecimento.voltas.pop(sessao, None)
        return (voltar(),) * 2 if voltar else None       # sem correcao recente: o "desfaz" e de outra acao
    if _LISTAR.fullmatch(t):
        return _listar()
    ultima = _ESQUECER_ULTIMA.fullmatch(t)
    sobre = None if ultima else _ESQUECER_SOBRE.fullmatch(t)
    if not ultima and not sobre:
        return None
    if ultima:
        alvo = [x for x in _itens() if x["origem"] in ("correcao", "usuario")][:1]
    else:
        querem = _palavras(sobre["x"] or "")
        if not querem:
            return ("Sobre o quê, senhor? Diga, por exemplo: esquece o que aprendeu sobre música.",) * 2
        alvo = [x for x in _itens() if querem <= _palavras(f"{x['de']} {x['para']}")]
    if not alvo:
        return ("Não encontrei nada aprendido sobre isso, senhor.",) * 2
    if sessao.startswith(_PROVA):
        return (f"(simulado) esqueceria {len(alvo)}.",) * 2
    return _tirar(alvo, sessao)


# ── Ganchos ──────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str | None:
    if not _DESFAZ.fullmatch(caderno._norm(pergunta[:80])):
        conhecimento.voltas.pop(sessao, None)            # mudou de assunto: "desfaz" volta a ser da ultima acao
    if sessao.startswith(_PROVA):
        return None                                      # a prova fixa nao pode virar um pedido que mexe no PC
    r = regra_para(pergunta)
    if not r:
        return None
    _contar_uso(r[0])
    return r[1]


def _contar_uso(ident: int) -> None:
    c = _conn()
    try:
        c.execute("UPDATE habilidades SET usos = usos + 1 WHERE id = ?", (ident,))
        c.commit()
    finally:
        c.close()


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 400:
        return None
    r = _controle(caderno._norm(pergunta), sessao)
    if r:
        return r
    lida = ler(pergunta)
    return _corrigir(lida, sessao) if lida else None


# ── Prova da noite ───────────────────────────────────────────────────────────

def conferir() -> list[dict]:
    """Cada regra como um caso: a frase (e uma variacao) ainda vira o pedido
    certo, e o pedido ainda e entendido como no dia da correcao. Nao executa."""
    import extras
    c = _conn()
    try:
        rotas = dict(c.execute("SELECT id, rota FROM correcoes_prova"))
    finally:
        c.close()
    casos, novas = [], []
    for i, frase, pedido, _ in reversed(regras()):
        falhas = []
        for dita in (frase, f"Sexta-Feira, {frase}, por favor"):
            r = regra_para(dita)
            if not r or r[1] != pedido:
                falhas.append(f"“{dita}” não vira mais “{pedido}”")
        final = extras.traduzir(pedido, f"{_PROVA}correcao")
        agora = conhecimento.rota(final)
        if i not in rotas:
            novas.append((i, agora))             # atalho antigo, sem referencia: vale a de hoje
        elif rotas[i].startswith(("comando", "v6")) and agora != rotas[i]:
            falhas.append(f"“{pedido}” era {rotas[i]} e virou {agora}")
        casos.append({"id": f"correção “{frase[:60]}”", "cat": "correcao", "pergunta": frase, "resposta": pedido,
                      "ok": not falhas, "falhas": falhas})
    if novas:
        c = _conn()
        try:
            c.executemany("INSERT OR REPLACE INTO correcoes_prova VALUES (?, ?)", novas)
            c.commit()
        finally:
            c.close()
    return casos
