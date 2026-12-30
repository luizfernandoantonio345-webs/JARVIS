"""Referencias: "cancela esse", "abre o segundo", "de novo", "o mesmo, mas as 10h", "e amanha?", "faz igual ontem".

As regras rapidas e as ferramentas so veem a frase; aqui a frase que depende da
conversa vira um pedido inteiro ANTES delas. Tudo por regra, com a memoria curta
de `_referencias/memoria`. Regra da casa: um candidato claro ou pergunta "Qual
deles, senhor?"; nunca chuta. Pedido repetido passa pelo caminho normal, entao o
que exige "sim" exige "sim" de novo.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from extras._referencias import memoria as mm
from extras._referencias.acoes import de_ontem
from extras._referencias.memoria import Item, Memoria
from extras._referencias.troca import ler, trocar
from features.commands import normalizar_par
from services import agir, ferramentas as fx
from services.ferramentas import _norm

ESPERA_S = 60
MAX_FRASE = 140
MAX_OPCOES = 4
MAX_EMBUTIR = 1200           # agir corta pedido maior que 1500 em partes
JANELA_ONTEM_S = 2 * 3600


@dataclass
class Direto:
    """Resposta que ja da para dar na hora, sem reescrever o pedido."""
    fazer: Callable[[str], tuple[str, str]]
    repete: bool = False     # "de novo" vale para ela


def _dizer(texto: str) -> Direto:
    return Direto(lambda s: (texto, texto))


SEM = _dizer("")             # e uma referencia, mas nao ha a que: a frase segue como veio


def _usar(nome: str, args: dict, repete: bool = False) -> Direto:
    return Direto(lambda s: agir.uma(nome, args, s), repete)


# ── Perguntar em vez de chutar ───────────────────────────────────────────────

_ORDEM = ("primeir", "segund", "terceir", "quart", "quint", "sext", "setim", "oitav", "non", "decim")
_ORD = rf"(?:(?:{'|'.join(_ORDEM)})[oa]|penultim[oa]|ultim[oa]|(?:numero |n |item |opcao )?\d{{1,2}}|(?:numero |opcao )(?:um|dois|tres|quatro))"
_NUM = {"um": 1, "dois": 2, "tres": 3, "quatro": 4}


def _posicao(ord_: str, total: int) -> int:
    """'segundo' -> 1. Fora da lista: -1."""
    p = ord_.split()[-1]
    n = (total if p.startswith("ultim") else total - 1 if p.startswith("penultim") else int(p) if p.isdigit() else
         _NUM.get(p) or _ORDEM.index(p[:-1]) + 1)
    return n - 1 if 0 < n <= total else -1


def _escolher(mem: Memoria, itens: list[Item], usar: Callable[[Item], Any], pergunta: str = "Qual deles, senhor?") -> Any:
    """Um candidato: usa. Varios: pergunta e a proxima fala escolhe."""
    feitos = [(i, r) for i in itens if (r := usar(i)) is not None]
    if not feitos:
        return SEM
    if len(feitos) == 1:
        return feitos[0][1]
    feitos = feitos[:MAX_OPCOES]
    mem.espera = (time.time() + ESPERA_S, feitos)
    card = pergunta + "\n" + "\n".join(f"{n}. {i.rotulo}" for n, (i, _) in enumerate(feitos, 1))
    fala = pergunta + " " + "; ".join(f"{n}, {i.rotulo[:60]}" for n, (i, _) in enumerate(feitos, 1)) + "."
    return Direto(lambda s: (card, fala))


_DESISTE = re.compile(r"(?:nao|nenhum[a]?(?: del[ea]s)?|deixa(?: pra la)?|esquece|cancela|nada|nao precisa|nao quero)")


def _resposta_da_escolha(mem: Memoria, t: str) -> Any:
    ate, opcoes = mem.espera
    if time.time() > ate:
        mem.espera = None
        return None
    if _DESISTE.fullmatch(t):
        mem.espera = None
        return _dizer("Tudo bem, não fiz nada.")
    m = re.fullmatch(rf"(?:e |quero |pode ser |esse |essa )?(?:[oa] )?({_ORD}|um|dois|tres|quatro)(?: (?:mesmo|del[ea]s|opcao))?", t)
    if m:
        i = _posicao(m.group(1), len(opcoes))
        if i < 0:
            return _dizer(f"São só {len(opcoes)} opções, senhor.")
        mem.espera = None
        return opcoes[i][1]
    ditas = set(re.findall(r"\w{3,}", t)) - {"esse", "essa", "pode", "ser", "quero"}
    serve = [r for i, r in opcoes if ditas and ditas <= set(re.findall(r"\w+", _norm(i.rotulo)))]
    if len(serve) == 1 and len(ditas) < 6:
        mem.espera = None
        return serve[0]
    if agir._SIM.match(t) or len(serve) > 1:     # "sim" nao diz qual
        return Direto(lambda s: ("Qual deles, senhor? Diga o número.",) * 2)
    mem.espera = None                            # mudou de assunto
    return None


# ── De novo ──────────────────────────────────────────────────────────────────

_FALOU = re.compile(r"(?:(?:pode |poderia )?repet(?:e|ir)(?: pra mim)?(?: (?:o que (?:voce |vc )?(?:disse|falou)|a (?:ultima )?resposta))|(?:pode |poderia )repetir|"
                    r"(?:fala|diz|me fala|me diz)(?: isso)? (?:de novo|outra vez|novamente))")
_REPETE = re.compile(r"(?:repete|repita)(?: (?:isso|esse|essa|a acao|o pedido))?(?: (?:de novo|outra vez))?")
_DE_NOVO = re.compile(r"(?:(?:faz|faca|fazer|tenta|tente|roda|executa) )?(?:isso |tudo )?(?:de novo|outra vez|novamente|mais uma vez|o mesmo|a mesma coisa|"
                      r"tudo igual)|(?:faz|faca) igual(?:zinho)?")
_VERBO_DE_NOVO = re.compile(r"(toc|abr|mand|envi|pesquis|procur|cri|marc|aument|abaix)\w*(?: (?:isso|esse|essa|ele|ela))? (?:de novo|outra vez|novamente|mais uma vez)")
_LEITURA = re.compile(r"(?:e |o que|qua(?:l|is|ndo|nt)|como|quem|onde|tem |vai |mostr|list|procur|busc|ach|encontr|pesquis|cota|clima|previsao|tempo|"
                      r"temperatura|noticia|le |leia|agenda|rotina|minha |meus? |me (?:diz|fala|mostr|cont|explic)|explic|sabe )")


def _e_pergunta(pedido: str) -> bool:
    return pedido.rstrip().endswith("?") or bool(_LEITURA.match(normalizar_par(pedido)[0]))


def _e_acao(pedido: str) -> bool:
    return not _e_pergunta(pedido) and bool(agir._PEDE.search(normalizar_par(pedido)[0]))


def _repetir(mem: Memoria, t: str) -> Any:
    ultimo = mem.pedido_atual()
    fala = _FALOU.fullmatch(t)
    if not fala and _REPETE.fullmatch(t):
        fala = not (isinstance(ultimo, Direto) or ultimo and _e_acao(ultimo))
    if fala:                                     # quer ouvir de novo, nao fazer de novo
        return _dizer(mem.resposta) if mem.resposta and mm.vale(mem.resposta_ts) else SEM
    m = _VERBO_DE_NOVO.fullmatch(t)
    if not (m or _REPETE.fullmatch(t) or _DE_NOVO.fullmatch(t)):
        return None
    if m and not (isinstance(ultimo, str) and normalizar_par(ultimo)[0].startswith(m.group(1))):
        return SEM
    return ultimo or SEM


_MESMO = re.compile(r"(?:(?:faz|faca|repete|marca|cria|poe|toca|quero|coloca) )?(?:o mesmo|a mesma coisa|igual|mais uma vez|mais uma?|outr[oa] igual|"
                    r"de novo|outra vez|(?<=repete )isso|(?<=faz )isso)\b[ ,]*(?:(?:mas|so que|porem|so)\b ?)*")


def _mudar(mem: Memoria, t: str, o: str, pergunta: bool) -> Any:
    base = mem.pedido_atual()
    mesmo = _MESMO.match(t)
    if not isinstance(base, str) or not (mesmo or re.match(r"e (?!se |ai\b|entao\b)", t)):
        return None
    resto = o[mesmo.end():] if mesmo else o[2:]
    m = ler(resto, base) if resto.strip() else None
    if not m:
        return None
    acao = _e_acao(base)
    # "e amanha?" depois de marcar algo e pergunta, nao outra marcacao
    if not mesmo and acao and (pergunta or not (m.hora or m.projeto or m.pessoa or "tambem" in t)):
        return None
    if not acao and not _e_pergunta(base):       # "hoje eu tenho prova" ... "e amanha?"
        return None
    return trocar(base, m, acao)


# ── Igual ontem ──────────────────────────────────────────────────────────────

_ONTEM = re.compile(r"(?:(?P<v>faz|faca|repete|toca|coloca|bota|abre|marca|cria|manda|quero) )?(?:tudo )?(?:o mesmo|a mesma(?: coisa| musica)?|igual(?:zinho)?|que nem|"
                    r"como|do mesmo jeito|o|a|de novo)?(?: (?:o|a|de|que|foi|eu|voce|pedi|fez|fiz|tocou|abriu|ouvi|mandei))* ontem(?: (?:a|de) (?:noite|manha|tarde))?")
_TIPOS = {"toca": r"(?:toc|coloc|bot|solt)", "coloca": r"(?:toc|coloc|bot|solt)", "bota": r"(?:toc|coloc|bot|solt)", "abre": r"(?:abr|inici)",
          "marca": r"(?:marc|me lembr|lembr|cri|agend)", "cria": r"(?:cri|marc|me lembr|adicion)", "manda": r"(?:mand|envi)"}


def _da_para_repetir(p: str) -> bool:
    t = normalizar_par(p)[0]
    return bool(_e_acao(p) and not _depende(t) and not _FIXAS.fullmatch(t))


def _igual_ontem(mem: Memoria, t: str) -> Any:
    m = _ONTEM.fullmatch(t)
    if not (m and (m.group("v") or re.search(r"\b(?:mesm[oa]|igual\w*|que nem|de novo)\b", t))):
        return None
    tipo = _TIPOS.get(m.group("v") or "", "")
    dia = [(ts, p) for ts, p in de_ontem(_da_para_repetir) if not tipo or re.match(tipo, normalizar_par(p)[0])]
    if not dia:
        return _dizer("Não achei no registro nenhum pedido de ontem para repetir, senhor.")
    alvo = time.time() - 86400
    unicos: dict[str, tuple[float, str]] = {}
    for ts, p in sorted(dia, key=lambda x: abs(x[0] - alvo)):
        unicos.setdefault(normalizar_par(p)[0], (ts, p))
    perto = [x for x in unicos.values() if abs(x[0] - alvo) <= JANELA_ONTEM_S] or list(unicos.values())
    itens = [Item("pedido", f"{p} ({datetime.fromtimestamp(ts):%Hh%M})", p) for ts, p in perto]
    return _escolher(mem, itens, lambda i: i.valor, "Qual pedido de ontem, senhor?")


# ── O segundo ────────────────────────────────────────────────────────────────

_NOMES = {"arquivo": "arquivo", "documento": "arquivo", "pdf": "arquivo", "foto": "arquivo", "lembrete": "lembrete", "compromisso": "lembrete",
          "tarefa": "tarefa", "projeto": "projeto", "noticia": "noticia", "item": "", "opcao": "", "resultado": "", "musica": "item", "link": "item"}
_NOME = rf"(?:{'|'.join(_NOMES)})"
_VERBOS = {"abre": r"abr(?:e|ir|a)|mostr[ae]", "le": r"l(?:e|er|eia)", "resume": r"resum[ae]", "cancela": r"cancel(?:a|ar|e)|apag(?:a|ue|ar)|remove|tira",
           "explica": r"(?:me )?(?:expli(?:ca|que)|detalha|fal[ae]|conta)|pesquis[ae]", "toca": r"to(?:ca|que)|coloca|bota",
           "conclui": r"conclui|risca|fiz|terminei|completa", "manda": r"(?:me )?(?:mand[ae]|envi[ae]|encaminh[ae])", "falta": r"o que (?:ainda )?falta"}
_ALGUM_VERBO = "|".join(f"(?P<{k}>{v})" for k, v in _VERBOS.items())
_FIM = r"(?: (?:da lista|del[ea]s|dess[ae]s|ai|pra mim|para mim|por favor|agora))*"
_ORDINAL = re.compile(rf"(?:{_ALGUM_VERBO})(?: mais)?(?: (?:sobre )?(?:[oa]|d[oa]|n[oa]))?(?: (?P<n1>{_NOME}))? (?P<ord>{_ORD})(?: (?P<n2>{_NOME}))?{_FIM}"
                      r"(?P<resto> (?:pr[oa]|para|por|pel[oa]|n[oa]|via) .+)?")
_E_O_ORDINAL = re.compile(rf"e (?:[oa] )?(?P<ord>{_ORD}){_FIM}")


def _verbo_de(m: re.Match) -> str:
    return next(k for k in _VERBOS if m.group(k))


def _aplicar(verbo: str, i: Item, resto: str = "") -> Any:
    """O pedido inteiro para este item, ou None se o verbo nao serve para ele."""
    if resto and verbo != "manda":
        return None
    if i.tipo == "arquivo":
        if verbo == "abre":
            return _usar("abrir_arquivo_escolhido", {"caminho": i.valor}, repete=True)
        # "resume o arquivo" sozinho nao oferece ferramentas: o modelo inventaria o conteudo
        return {"le": f"lê o arquivo {i.valor}", "resume": f"lê o arquivo {i.valor} e resume", "explica": f"lê o arquivo {i.valor} e explica",
                "cancela": f"apaga o arquivo {i.valor}", "manda": f"manda o arquivo {i.valor}{resto}"}.get(verbo)
    if i.tipo == "lembrete" and verbo == "cancela":
        return _usar("cancelar_lembrete_escolhido", {"id": i.valor})
    if i.tipo == "tarefa" and verbo == "conclui":
        return _usar("concluir_tarefa_escolhida", {"id": i.valor})
    if i.tipo == "projeto":
        return {"abre": f"abre o projeto {i.valor}", "falta": f"o que falta no projeto {i.valor}?"}.get(verbo)
    if i.tipo in ("noticia", "item") and fx.sem_ordens(i.valor) == i.valor:     # texto que pode ter vindo de fora
        if verbo == "explica":
            return f"pesquisa sobre {i.valor}" if i.tipo == "noticia" else f"explica “{i.valor}”"
        if verbo == "toca" and i.tipo == "item":
            return f"toca {i.valor}"
    return None


def _ordinal(mem: Memoria, t: str, o: str) -> Any:
    lista = mem.lista_atual()
    m = _ORDINAL.fullmatch(t)
    if m:
        verbo, resto = _verbo_de(m), o[m.start("resto"):m.end("resto")] if m.group("resto") else ""
    elif (m := _E_O_ORDINAL.fullmatch(t)) and mem.verbo:
        verbo, resto = mem.verbo, ""
    else:
        return None
    d = m.groupdict()
    quer = _NOMES.get(d.get("n1") or d.get("n2") or "", "")
    if quer and lista and lista[0].tipo != quer:
        lista = []
    if not lista:
        if m["ord"].startswith("ultim") and quer and len(c := mem.candidatos(quer)) == 1:
            return _aplicar(verbo, c[0], resto) or SEM
        return SEM
    if lista[0].tipo == "lembrete" and re.fullmatch(r"(?:segund|quart|quint|sext)a", m["ord"]):
        return SEM                               # "cancela a segunda": o dia da semana
    i = _posicao(m["ord"], len(lista))
    if i < 0:
        return _dizer(f"A lista só tem {len(lista)}, senhor.")
    r = _para_quem(mem, resto, lambda x: _aplicar(verbo, lista[i], x))
    if r is None:
        return SEM
    mem.verbo = verbo
    mem.ver(lista[i].tipo, [lista[i]])
    return r


# ── Esse, isso, ele ──────────────────────────────────────────────────────────

_ESSE = re.compile(rf"(?:{_ALGUM_VERBO}) (?:o |a )?(?:ess[ea]|est[ea]|isso|isto|el[ea])(?: mesmo)?(?: (?P<n1>arquivo|documento|pdf|lembrete|compromisso|tarefa|projeto))?{_FIM}")
_ALVO = {"abre": ("arquivo",), "le": ("arquivo",), "resume": ("arquivo",), "cancela": ("lembrete", "arquivo"), "conclui": ("tarefa",)}
_ESSE_NOME = re.compile(r"\b(?P<p>[nd]?)(?:ess[ea]|est[ea]|[oa] mesm[oa]) (?P<n>projeto|arquivo|documento|pdf|lembrete)\b|"
                        r"\b(?P<q>[nd])[oa] mesmo (?P<k>projeto|arquivo|documento)\b")
_MANDA = re.compile(r"(?P<v>(?:me )?(?:mand[ae]|envi[ae]|encaminh[ae]|repass[ae])) (?:isso|isto|ess[ea]|est[ea])"
                    r"(?: (?P<n>arquivo|documento|pdf|texto|resumo|resposta|mensagem|lista))?(?P<resto> (?:pr[oa]|para|por|pel[oa]|n[oa]|ao?|via) .+)?")


def _pronome(mem: Memoria, t: str) -> Any:
    m = _ESSE.fullmatch(t)
    if not m or (verbo := _verbo_de(m)) in ("manda", "falta"):
        return None
    if re.match(r"cancela isso", t):
        return None                              # ja e o "desfazer"
    quer = _NOMES.get(m.group("n1") or "", "")
    for tipo in (quer,) if quer else _ALVO.get(verbo, ()):
        # sem dizer o que, so vale o que acabou de aparecer
        itens = mem.candidatos(tipo, so_da_ultima=not quer)
        if tipo == "lembrete" and itens:
            itens = _marcados(itens)
        if itens:
            return _escolher(mem, itens, lambda i: _aplicar(verbo, i))
    return SEM


def _marcados(itens: list[Item]) -> list[Item]:
    from services import lembretes as lb
    with lb._conn() as c:
        vivos = {r[0] for r in c.execute("SELECT id FROM lembretes WHERE feito=0")}
    return [i for i in itens if i.valor in vivos]


def _esse_nome(mem: Memoria, t: str, o: str) -> Any:
    m = _ESSE_NOME.search(t)
    if not m or len(t) > 100:
        return None
    tipo = _NOMES[m.group("n") or m.group("k")]
    prep = {"n": "no", "d": "do"}.get(m.group("p") or m.group("q") or "", "o")

    def usar(i: Item) -> str:
        nome = f"lembrete de {_so_texto(i)}" if tipo == "lembrete" else f"{tipo} {i.valor}"
        frase = f"{o[:m.start()]}{prep} {nome}{o[m.end():]}"
        return f"lê o arquivo {i.valor} e {frase}" if tipo == "arquivo" and re.match(r"resum|expli|tradu|o que", t) else frase
    return _escolher(mem, mem.candidatos(tipo), usar)


def _so_texto(i: Item) -> str:
    return (fx._ler_lembretes([i.valor]) or [(i.rotulo,)])[0][0]


def _para_quem(mem: Memoria, resto: str, montar: Callable[[str], Any]) -> Any:
    """Monta o pedido com 'pra ele' -> 'para João'. Mais de uma pessoa possivel: pergunta. Nenhuma: fica 'ele'."""
    m = re.search(r"\b(pra|para|pro|com|ao?) (el[ea])\b", resto, re.I)
    pessoas = [p for p in mem.pessoas_atuais() if mm.combina(p, m.group(2).lower())] if m else []
    if not pessoas:
        return montar(resto)
    prep = "com" if m.group(1).lower() == "com" else "para"
    return _escolher(mem, [Item("pessoa", p, p) for p in pessoas],
                     lambda i: montar(f"{resto[:m.start()]}{prep} {i.valor}{resto[m.end():]}"), "Para quem, senhor?")


def _manda(mem: Memoria, t: str, o: str) -> Any:
    m = _MANDA.fullmatch(t)
    if not m:
        return None
    n, verbo = m.group("n") or "", o[:m.end("v")]
    resto = o[m.start("resto"):m.end("resto")] if m.group("resto") else ""
    arquivos = [] if n and n not in _NOMES else mem.candidatos("arquivo", so_da_ultima=not n)
    if len(arquivos) > 1:                        # primeiro qual arquivo; a pessoa so entra se for uma so
        certo = _para_quem(mem, resto, lambda x: x)
        certo = certo if isinstance(certo, str) else resto
        return _escolher(mem, arquivos, lambda i: f"{verbo} o arquivo {i.valor}{certo}")
    if arquivos:
        corpo = f"{verbo} o arquivo {arquivos[0].valor}"
    elif n in _NOMES or not mem.resposta or mem.resposta_n != mem.n or not mm.vale(mem.resposta_ts):
        return SEM
    elif len(mem.resposta) > MAX_EMBUTIR:
        return _dizer("A última resposta é longa demais para mandar inteira, senhor. Peça um resumo antes.")
    else:
        corpo = f"{verbo} “{fx.sem_ordens(mem.resposta)}”"
        if _vira_outra_coisa(corpo + resto):
            return SEM
    return _para_quem(mem, resto, lambda x: corpo + x)


def _vira_outra_coisa(frase: str) -> bool:
    """O texto embutido faria uma regra fixa ("cancela todos os lembretes") ou uma
    pesquisa na internet disparar? Entao ele nao entra no pedido."""
    from services import command_agent as ca, internet
    rascunho = "referencias-conferir"
    try:
        return bool(internet.precisa_internet(frase) or ca.entender(frase, rascunho, usar_llm=False))
    finally:
        ca._PENDENTE.pop(rascunho, None)


def _para_ele(mem: Memoria, t: str, o: str) -> Any:
    if not mm._FALA_COM.search(t) or not re.search(r"\b(?:pra|para|pro|com) el[ea]\b", t) or mm.pessoas_em(o):
        return None
    r = _para_quem(mem, o, lambda x: x)
    return r if r != o else None


# ── O encaixe ────────────────────────────────────────────────────────────────

# confirmacao, comando curto e conversa: nunca mudam nem viram "o ultimo pedido"
_FIXAS = re.compile(r"(?:para|pare|parar|pausa|pause|continua|continuar|volta|stop|silencio|desfaz|desfazer|cancela|cancelar|cancela isso|"
                    r"obrigad[oa]|muito obrigad[oa]|valeu|oi|ola|tchau|legal|beleza|show|perfeito|entendi|certo|ta bom|ta|tudo bem|bom dia|boa tarde|boa noite)"
                    r"(?: (?:senhora?|friday|jarvis|por favor))*")
_CAUDA = re.compile(r"(?: (?:por favor|(?<!projeto )(?<! n[oa] )(?<! d[oa] )(?<! [oa] )(?:friday|jarvis)|pra mim|para mim))+$")


def _depende(t: str) -> bool:
    """A frase so faz sentido com a conversa?"""
    return any(rx.fullmatch(t) for rx in (_REPETE, _DE_NOVO, _FALOU, _VERBO_DE_NOVO, _ONTEM, _ORDINAL, _E_O_ORDINAL, _ESSE, _MANDA)) or bool(
        re.match(r"(?:e(?: \w+){1,4}$|o mesmo\b|a mesma coisa\b)", t))


def _resolver(mem: Memoria, t: str, o: str, pergunta: bool) -> Any:
    for regra in (lambda: _igual_ontem(mem, t), lambda: _repetir(mem, t), lambda: _mudar(mem, t, o, pergunta), lambda: _ordinal(mem, t, o),
                  lambda: _manda(mem, t, o), lambda: _pronome(mem, t), lambda: _esse_nome(mem, t, o), lambda: _para_ele(mem, t, o)):
        r = regra()
        if r is not None:
            return r
    return None


def _guardar(mem: Memoria, pedido: Any) -> None:
    mem.pedido, mem.pedido_ts = pedido, time.time()
    mem.n += 1
    if isinstance(pedido, str):
        for tipo, (_, _, itens) in list(mem.vistos.items()):
            if len(itens) == 1 and str(itens[0].valor) in pedido:
                mem.ver(tipo, itens)             # continua sendo o assunto
        for p in mm.pessoas_em(pedido):
            mem.pessoas[p] = time.time()
        while len(mem.pessoas) > 6:
            mem.pessoas.pop(min(mem.pessoas, key=mem.pessoas.get))


def _completa(mem: Memoria, sessao: str, frase: str) -> bool:
    """A frase responde a uma pergunta de outra parte ("Quando devo lembrar?")? Junta ao pedido, sem mexer nela."""
    from services import command_agent as ca, lembretes as lb, revisao
    if revisao.ativa(sessao) or lb.resposta_ao_disparo(_norm(frase)):
        return True
    p = ca._pendente(sessao)
    tipo = (p or {}).get("intent", {}).get("intent")
    if tipo not in ("lembrete_criar", "tocar"):
        return False
    base = mem.pedido_atual()
    if tipo == "tocar":
        _guardar(mem, f"toca {frase}")
    elif isinstance(base, str):
        _guardar(mem, f"{base.rstrip(' .!?')} {frase}")
    return True


def traduzir(pergunta: str, sessao: str) -> str | None:
    from services.chat_service import MARCA_PEDIDO, PREFIXO_PROVA
    if (sessao or "").startswith(PREFIXO_PROVA) or MARCA_PEDIDO in pergunta or "```" in pergunta or len(pergunta) > 1500:
        return None
    mem = mm.da(sessao)
    with mm.trava:
        # o WebSocket passa a mesma frase duas vezes seguidas: a segunda nao conta
        if mem.ultima[0] == pergunta and time.time() - mem.ultima[2] < 3 and mem.ultima[1]:
            return mem.ultima[1]
        mem.pronto = None
        t, o = normalizar_par(pergunta)
        t = _CAUDA.sub("", t)
        o = o[:len(t)]
        if not t:
            return None
        r = _resposta_da_escolha(mem, t) if mem.espera else None
        if r is None:
            if agir._SIM.match(t) or agir._NAO.match(t) or _FIXAS.fullmatch(t) or _completa(mem, sessao, pergunta.strip()):
                return None
            r = _resolver(mem, t, o, "?" in pergunta[-3:]) if len(t) <= MAX_FRASE else None
        if r is SEM:
            return None
        if isinstance(r, Direto):
            mem.pronto = r
            if r.repete:
                _guardar(mem, r)
            return None
        if r is None and _depende(t):            # nao deu para entender: nao e um pedido que se repita
            return None
        _guardar(mem, r or pergunta)
        mem.ultima = (pergunta, r, time.time())
        return r


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    mem = mm.da(sessao)
    with mm.trava:
        pronto, mem.pronto = mem.pronto, None
    return pronto.fazer(sessao) if pronto else None


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    mem = mm.da(sessao)
    if mem.espera or not resposta.strip():       # a "resposta" foi a nossa pergunta
        return
    pedido = mem.pedido if isinstance(mem.pedido, str) else ""
    mm.guardar_resposta(mem, pedido, resposta)
