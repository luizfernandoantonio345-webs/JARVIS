"""Le "novo freela: site da Ana, 1500 reais, metade agora, entrega dia 20/01" por regra.

Cada parte entendida sai da frase; o que sobra e o projeto, o cliente e o escopo.
Nada e chutado calado: tudo volta na pergunta antes de gravar.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from extras._email_agenda.pedido import nfc
from utils.texto import plano

from . import dinheiro as din
from .banco import Parcela
from .datas import DATA, DataInvalida, hoje, ler, mais_meses


@dataclass
class Ficha:
    cliente: str = ""
    projeto: str = ""
    valor: int = 0
    entrega: date | None = None
    virou_ano: bool = False
    escopo: str = ""
    partes: list[tuple] = field(default_factory=list)    # (quanto, marco, vence)
    vezes: tuple[int, int] | None = None                 # (parcelas, dia do mes)
    pago: Fraction | int | None = None
    erro: str = ""
    id: str = ""
    ate: float = 0


INICIO = re.compile(
    r"^(?:(?:ei|ok|oi|friday|jarvis|por favor)[\s,.!:]+)*"
    r"(?P<verbo>(?:cadastr[ae]r?|registr[ae]r?|adicion[ae]r?|anot[ae]r?|cri[ae]r?|fechei|peguei|consegui)(?: ai)?(?: que (?:eu )?(?:fechei|peguei|consegui))? )?"
    r"(?:mais )?(?:um |o )?(?P<novo>novo )?(?:freela(?:nce|ncer)?|trampo|bico)(?P<novo2> novo)?\b(?P<resto>.*)$", re.S)
_Q = rf"(?:(?:a )?outra metade|metade|(?:o )?rest(?:o|ante)|\d{{1,3}} ?(?:%|por cento)|{din.VALOR})"
_AGORA = r"agora|adiantad[oa]|de entrada|n[ao] (?:assinatura|comeco|inicio|fechamento)"
_FIM = r"na entrega|no (?:final|fim)|depois|quando (?:eu )?(?:entregar|terminar)"
_PAGO = re.compile(rf"(?:\bja )?\b(?:(?:me )?pagou|recebi|adiantou) (?P<a>{_Q})(?: adiantad[oa])?|(?P<b>{_Q}) (?:ja )?(?:foi )?(?:pag[oa]|recebid[oa])\b")
_PARTE = re.compile(rf"\bentrada de (?P<e>{_Q})|(?P<q>{_Q})(?: (?:fica|e|paga))?(?: (?:pra|para|pro|em|ate))? (?P<w>{_AGORA}|{_FIM}|{DATA})")
_VEZES = re.compile(rf"(?:(?:parcelad[oa]|dividid[oa]) )?(?:em )?\b(?P<n>\d{{1,2}}|{din.SEQ}) ?(?:x\b|vezes\b|parcelas\b)(?: iguais)?(?: de (?P<v>{din.VALOR}))?"
                    rf"(?:,? (?:todo |no )?dia (?P<d>\d{{1,2}})(?!/|\d| de))?")
_TUDO_AGORA = re.compile(r"\b(?:pagamento )?(?:a vista|tudo agora)\b")
_TUDO_FIM = re.compile(rf"\b(?:tudo|so|pagamento|paga|recebo) (?:so )?(?:{_FIM})\b")
_ENTREGA = re.compile(rf"\b(?:com |a |o )?(?:data de )?(?:entrega|prazo|entregar|pront[oa])(?: (?:e|para|pra|pro|no|em|ate|de|fica))*\s*:? ?(?P<d>{DATA})")
_DATA_SOLTA = re.compile(rf"(?:\b(?:ate|para|pra|pro)(?: o)? )?(?P<d>{DATA})")
_ESCOPO = re.compile(r"\b(?:o )?escopo(?: e\b|:| com\b)? *(?P<x>[^;]+?)(?=;|$|, ?(?:valor|entrega|prazo|metade|r\$))")
_CAMPO = re.compile(r"(?:^|[,;.] ?)(?:nao,? ?)?(?:o |a )?(?P<c>cliente|projeto)(?: e\b|:| se chama\b)? *(?P<x>[^,;]+)")
_ANTES_VALOR = re.compile(r"(?:\b(?:no )?valor(?: total)?(?: e| de|:)?|\bpor|\bcusta(?:ndo)?|\bfica em|\bvai pagar|\bsao|\bcobrei) *$")
_VAZIO = re.compile(r"(?:\b(?:e|a|o|de|do|da|em|por|com|para|pra|pro|no|na|nao|sao|era|entrega|prazo|valor|pagamento|muda|mudar|troca|na verdade|ok)\b|[\s.:;!-])+")
_ELO = re.compile(r" (?P<p>d[aeo]s?|pr[ao]|para(?: [ao])?|com(?: [ao])?) ")


def _quanto(q: str):
    if "metade" in q:
        return Fraction(1, 2)
    if "rest" in q:
        return None
    if (m := re.match(r"(\d+) ?(?:%|por)", q)):
        return Fraction(min(int(m.group(1)), 100), 100)
    return din.centavos(q)


def dividir(t: str) -> tuple[str, str]:
    """'site da Ana' -> ('site', 'Ana'). Sem cliente claro: (texto, '')."""
    elos = list(_ELO.finditer(plano(t)))
    com_nome = [m for m in elos if m["p"] != "de" and t[m.end():m.end() + 1].isupper()
                and not re.match(r"[A-Z]{2,3}\b(?! [A-Z]{2})", t[m.end():])]      # "de RH", "do PDV" nao sao gente
    m = com_nome[0] if com_nome else elos[-1] if elos and (elos[-1]["p"] != "de" or t[elos[-1].end():][:1].isupper()) else None
    return (t[:m.start()].strip(), t[m.end():].strip()) if m else (t.strip(), "")


def _nome(t: str) -> str:
    t = t.strip(" .,;:!?-\"“”")[:60]
    return t.title() if t.islower() else t


def ler_corpo(texto: str, prep: bool = False) -> tuple[Ficha, list[str]]:
    """(o que entendi, o que sobrou). `prep`: veio "novo freela DA Ana"."""
    f, t = Ficha(), nfc(texto).replace("\n", ", ")
    liso = plano(t)

    def tirar(a: int, b: int) -> None:
        nonlocal t, liso
        t, liso = (x[:a] + ";" * (b - a) + x[b:] for x in (t, liso))

    def data(x: str) -> date | None:
        try:
            return ler(x, hoje())
        except DataInvalida as e:
            f.erro = f.erro or f"{e} ({x.strip()})"
            return None

    if (m := _ESCOPO.search(liso)):
        f.escopo = t[m.start("x"):m.end("x")].strip(" .")
        tirar(*m.span())
    while (m := _CAMPO.search(liso)):
        setattr(f, m["c"], _nome(t[m.start("x"):m.end("x")]) if m["c"] == "cliente" else t[m.start("x"):m.end("x")].strip(" ."))
        tirar(*m.span())
    if (m := _PAGO.search(liso)):
        f.pago = _quanto(m["a"] or m["b"])
        tirar(*m.span())
    if (m := _VEZES.search(liso)):
        n = int(m["n"]) if m["n"].isdigit() else din.por_extenso(m["n"]) or 0
        if 1 <= n <= 36:
            f.vezes = (n, int(m["d"] or 0))
            if m["v"] and (v := din.centavos(m["v"])):
                f.valor = v * n
            tirar(*m.span())
        else:
            f.erro = f"não entendi em quantas parcelas ({m.group().strip()})"
    for rx, marco in ((_TUDO_AGORA, "agora"), (_TUDO_FIM, "entrega")):
        if (m := rx.search(liso)):
            f.partes.append((None, marco, None))
            tirar(*m.span())
    if (m := _ENTREGA.search(liso)):
        f.entrega = data(m["d"])
        dita = m["d"]
        tirar(*m.span())
    else:
        dita = ""
    while (m := _PARTE.search(liso)):
        w = m["w"] or "agora"
        q = _quanto(m["e"] or m["q"])
        if re.fullmatch(DATA, w) and w != "hoje":
            if isinstance(q, int) and not f.partes and not f.entrega and not din.achar(liso[:m.start()] + ";" + liso[m.end():]):
                f.valor, f.entrega, dita = f.valor or q, data(w), w      # "1500 reais dia 20/01": total e entrega
            else:
                f.partes.append((q, "data", data(w)))
        else:
            f.partes.append((q, "entrega" if re.fullmatch(_FIM, w) else "agora", None))
        tirar(*m.span())
    if not f.entrega and not f.erro and (m := _DATA_SOLTA.search(liso)):
        f.entrega, dita = data(m["d"]), m["d"]
        tirar(*m.span())
    if (v := din.achar(liso)):
        if f.valor and f.valor != v.centavos and f.vezes:        # "3 mil em 3x de 900"
            f.erro = f.erro or f"as parcelas somam {din.brl(f.valor)}, mas o total dito é {din.brl(v.centavos)}"
        f.valor = v.centavos
        a = _ANTES_VALOR.search(liso[:v.ini])
        tirar(a.start() if a else v.ini, v.fim)
    if not f.valor and len(f.partes) == 1 and isinstance(f.partes[0][0], int):   # "1500 na entrega"
        f.valor, f.partes = f.partes[0][0], [(None, *f.partes[0][1:])]
    f.virou_ano = bool(f.entrega and f.entrega.year > hoje().year and (f.entrega - hoje()).days > 300 and not re.search(r"\d{4}|/\d+/", dita))
    pedacos = [re.sub(r"^(?:e|com) |\s(?:e|com|por|no|de)$", "", p.strip(" .:-!")).strip() for p in re.split(r"[,;]+|\.\s", t)]
    pedacos = [p for p in pedacos if p and not _VAZIO.fullmatch(plano(p))]
    return f, pedacos


def novo(frase: str) -> Ficha | None:
    """A ficha de um cadastro, ou None se a frase nao e um."""
    t = nfc(frase)
    m = INICIO.match(plano(t))
    if not m or not (m["verbo"] or m["novo"] or m["novo2"]):
        return None
    resto = t[m.start("resto"):]
    liso = plano(resto)
    marca = re.match(r"\s*[:–-]", liso)
    prep = re.match(r"\s*(?:d[aeo]s?|pr[ao]|para(?: [ao])?|com(?: [ao])?) ", liso)
    ordem = bool(m["verbo"]) and not re.match(r"fechei|peguei|consegui", m["verbo"])
    vazio = not liso.strip(" .!:,")
    if frase.rstrip().endswith("?"):
        return None
    if not vazio and not marca:
        tem = din.achar(liso)
        if not (tem or ordem and prep) or not (prep or re.match(r"\s*,", liso)):
            return None
    f, sobras = ler_corpo(resto[prep.end():] if prep else resto.lstrip(" :–-,"))
    if sobras and not (f.projeto and f.cliente):
        proj, cli = dividir(sobras.pop(0))
        if prep and not cli:                     # "novo freela da Ana: site"
            proj, cli = "", proj
            if ":" in cli:
                cli, _, proj = (x.strip() for x in cli.partition(":"))
            elif sobras:
                proj = sobras.pop(0)
        elif not cli and sobras and re.match(r"(?:para|pr[ao]|d[ao]|com) ", plano(sobras[0]) + " "):
            cli = re.sub(r"^\S+ (?:[ao] )?", "", sobras.pop(0))
        f.projeto, f.cliente = f.projeto or proj, f.cliente or _nome(cli)
    if sobras:
        f.escopo = "; ".join(x for x in [f.escopo, *sobras] if x)
    return f


def ajustar(f: Ficha, frase: str, falta: str = "") -> bool:
    """"o valor é 1800", "entrega dia 25": muda a ficha que esta na tela. False = nao era sobre ela."""
    if len(frase) > 200 or frase.rstrip().endswith("?"):
        return False
    novo_, sobras = ler_corpo(re.sub(r"^\s*n[aã]o\s*[,.]?\s+", "", nfc(frase), flags=re.I))
    if sobras:
        if falta == "cliente" and len(sobras) == 1 and len(sobras[0].split()) <= 5 and not novo_.valor:
            f.cliente = _nome(re.sub(r"^(?:é |e )?(?:para |pra |pro |d[ao] )?(?:a |o )?", "", sobras[0], flags=re.I))
            return bool(f.cliente)
        return False
    if falta == "valor" and not novo_.valor and (c := din.centavos(plano(nfc(frase)).strip(" .!"))):
        novo_.valor = c
    if novo_.erro:
        f.erro = novo_.erro
        return True
    achou = False
    for campo in ("cliente", "projeto", "valor", "escopo", "pago"):
        if (v := getattr(novo_, campo)):
            setattr(f, campo, v)
            achou = True
    if novo_.entrega:
        f.entrega, f.virou_ano, achou = novo_.entrega, novo_.virou_ano, True
    if novo_.partes or novo_.vezes:
        f.partes, f.vezes, achou = novo_.partes, novo_.vezes, True
    return achou


def pago_de(f: Ficha) -> int:
    return int(f.valor * f.pago) if isinstance(f.pago, Fraction) else f.pago or 0


def parcelas(f: Ficha) -> list[Parcela]:
    """Soma exatamente o valor; ValueError explica quando nao fecha."""
    h = hoje()
    if f.vezes:
        n, dia = f.vezes
        base, resto = divmod(f.valor, n)
        if not base or dia > 31:
            raise ValueError("não consegui dividir em parcelas")
        inicio = mais_meses(h, 0, dia) if dia else h
        inicio = mais_meses(h, 1, dia) if inicio < h else inicio
        return [Parcela(base + (i < resto), "data", mais_meses(inicio, i, dia or h.day)) for i in range(n)]
    partes = list(f.partes)
    if pago_de(f) and not any(m == "agora" for _, m, _ in partes):
        partes.insert(0, (pago_de(f), "agora", None))
    if not partes:
        return [Parcela(f.valor, "indefinido")]
    saida, sobra, fracoes = [], f.valor, sum((q for q, *_ in partes if isinstance(q, Fraction)), Fraction(0))
    for q, marco, vence in partes:
        v = sobra if q is None else int(f.valor * q) if isinstance(q, Fraction) else q
        sobra -= v
        if v:
            saida.append(Parcela(v, "entrega" if marco == "entrega" else "data", h if marco == "agora" else vence))
    if sobra < 0:
        raise ValueError("as parcelas somam mais que o valor total")
    if sobra and fracoes == 1:
        saida[-1].valor += sobra                 # centavo impar
    elif sobra:
        saida.append(Parcela(sobra, "entrega"))
    return saida
