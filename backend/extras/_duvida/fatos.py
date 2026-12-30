"""Fatos de um texto (datas, numeros, nomes, codigos) e se dois textos concordam.

So regras: o modelo de 7B diria que concordam. "1822" bate com "7 de setembro de
1822", 15% com 15,0%, "Cabral" com "Pedro Álvares Cabral"; Pedro I nao bate com Pedro II.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher


def norm(x: str) -> str:
    x = "".join(c for c in unicodedata.normalize("NFKD", (x or "").replace("º", "").replace("ª", "").lower())
                if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", x).strip()


# ── Datas ────────────────────────────────────────────────────────────────────
_MESES = "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro".split()
_MES = "|".join(_MESES)
_ROMANO = r"[ivxlcdm]+"
_AC = r"(?:\s*(a|d)\.?\s?c\b\.?)?"


@dataclass(frozen=True)
class Data:
    dia: int | None = None
    mes: int | None = None
    ano: int | None = None          # negativo = a.C.
    ate: int | None = None          # seculo ou decada: o ano vai de `ano` ate `ate`

    def bate(self, o: "Data") -> bool:
        comum = False
        for a, b in ((self.dia, o.dia), (self.mes, o.mes)):
            if a and b:
                if a != b:
                    return False
                comum = True
        if self.ano is None or o.ano is None:
            return comum
        return self.ano <= (o.ate or o.ano) and o.ano <= (self.ate or self.ano)


def romano(r: str) -> int:
    v = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    n = [v[c] for c in r]
    return sum(-a if a < b else a for a, b in zip(n, n[1:] + [0]))


def _seculo(m: re.Match) -> Data:
    s = int(m[1]) if m[1].isdigit() else romano(m[1])
    return Data(ano=-s * 100, ate=-(s - 1) * 100 - 1) if m[2] == "a" else Data(ano=(s - 1) * 100 + 1, ate=s * 100)


def _decada(m: re.Match) -> Data:
    d = int(m[1])
    d += 1900 if d < 100 else 0
    return Data(ano=d, ate=d + 9)


def _ano(ano: str, era: str | None) -> int:
    return -int(ano) if era == "a" else int(ano)


_DATAS = (
    (rf"\bsec(?:ulo|\.)? ({_ROMANO}|\d{{1,2}})\b{_AC}", _seculo),
    (r"\b(?:decada de|anos) (\d{2}(?:\d{2})?)\b", _decada),
    (rf"\b(\d{{1,2}}) (?:de )?({_MES})(?:,? (?:de |do ano de )?(\d{{3,4}}|\d{{1,2}}(?= ?[ad]\.? ?c\b))\b{_AC})?",
     lambda m: Data(int(m[1]), _MESES.index(m[2]) + 1, _ano(m[3], m[4]) if m[3] else None)),
    (rf"\b({_MES})(?:,? (?:de )?(\d{{3,4}}|\d{{1,2}}(?= ?[ad]\.? ?c\b))\b{_AC})?",
     lambda m: Data(None, _MESES.index(m[1]) + 1, _ano(m[2], m[3]) if m[2] else None)),
    (r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", lambda m: Data(int(m[1]), int(m[2]), int(m[3])) if int(m[2]) < 13 else None),
    (r"\b(\d{4})-(\d{2})-(\d{2})\b", lambda m: Data(int(m[3]), int(m[2]), int(m[1]))),
    (r"\b(\d{1,4}) (?:(a|d)\.? ?c\b\.?)", lambda m: Data(ano=_ano(m[1], m[2]))),
    (r"(?<![\d.,])(1\d{3}|20\d{2}|2100)(?![\d%]|[.,]\d)", lambda m: Data(ano=int(m[1]))),
)
_DATAS = tuple((re.compile(p), f) for p, f in _DATAS)


def datas(texto: str) -> list[Data]:
    t, achadas = re.sub(r"\b1o (?=de )", "1 ", norm(texto)), []
    for regex, monta in _DATAS:
        def troca(m, monta=monta):
            d = monta(m)
            if d is None:
                return m[0]
            achadas.append((m.start(), d))
            return " " * len(m[0])                  # apaga: "1822" nao conta de novo; a posicao fica
        t = regex.sub(troca, t)
    return [d for _, d in sorted(achadas, key=lambda x: x[0])]


# ── Numeros ──────────────────────────────────────────────────────────────────
_PALAVRA = dict(zip("zero um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis "
                    "dezessete dezoito dezenove".split(), range(20)))
_PALAVRA |= {"uma": 1, "duas": 2, "catorze": 14}
_PALAVRA |= dict(zip("vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), range(20, 100, 10)))
_PALAVRA |= {"cem": 100, "cento": 100} | dict(zip(
    "duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos".split(), range(200, 1000, 100)))
_ESCALA = {"mil": 1e3, "milhao": 1e6, "milhoes": 1e6, "mi": 1e6, "bilhao": 1e9, "bilhoes": 1e9, "bi": 1e9,
           "trilhao": 1e12, "trilhoes": 1e12}
# (grandeza, quanto vale na unidade base)
_UNIDADES = {
    "km/h": ("velocidade", 1 / 3.6), "km/s": ("velocidade", 1000), "m/s": ("velocidade", 1),
    "quilometros por hora": ("velocidade", 1 / 3.6), "quilometros por segundo": ("velocidade", 1000),
    "metros por segundo": ("velocidade", 1),
    "quilometros quadrados": ("area", 1e6), "km²": ("area", 1e6), "km2": ("area", 1e6), "metros quadrados": ("area", 1),
    "m²": ("area", 1), "m2": ("area", 1), "hectares": ("area", 1e4),
    "km": ("m", 1000), "quilometros": ("m", 1000), "quilometro": ("m", 1000), "metros": ("m", 1), "metro": ("m", 1), "m": ("m", 1),
    "cm": ("m", .01), "centimetros": ("m", .01), "mm": ("m", .001), "milimetros": ("m", .001),
    "kg": ("g", 1000), "quilos": ("g", 1000), "quilogramas": ("g", 1000), "toneladas": ("g", 1e6), "gramas": ("g", 1), "g": ("g", 1),
    "horas": ("s", 3600), "hora": ("s", 3600), "h": ("s", 3600), "minutos": ("s", 60), "minuto": ("s", 60), "min": ("s", 60),
    "segundos": ("s", 1), "segundo": ("s", 1), "%": ("%", 1), "por cento": ("%", 1),
    "litros": ("l", 1), "litro": ("l", 1), "ml": ("l", .001), "mililitros": ("l", .001),
}
_UNID = "|".join(re.escape(u) for u in sorted(_UNIDADES, key=len, reverse=True))
_NUMERO = re.compile(rf"(?<![\w.,])(-?\d+(?:[.,]\d+)*)(?:\s*({'|'.join(_ESCALA)})\b)?(?:\s*(?:de )?({_UNID})(?![\w²/]))?")
_EXTENSO = re.compile(r"\b(?:%s)(?: (?:e )?(?:%s))*\b" % (("|".join([*_PALAVRA, *_ESCALA]),) * 2))


@dataclass(frozen=True)
class Numero:
    valor: float
    grandeza: str = ""
    cru: str = ""

    def bate(self, o: "Numero") -> bool:
        if self.grandeza and o.grandeza and self.grandeza != o.grandeza:
            return False
        a, b = self.valor, o.valor
        if a == b:
            return True
        if not (self.grandeza and o.grandeza):          # "8.848" e "8.848 metros": a unidade falta num deles
            a, b = float(_valor(self.cru)), float(_valor(o.cru))
            if a == b:
                return True
        # contagem pequena e exata (206 ossos nao sao 207); medida e numero grande vem arredondados
        contagem = min(abs(a), abs(b)) < 1000 and a.is_integer() and b.is_integer() and not (self.grandeza and o.grandeza)
        return not contagem and abs(a - b) <= .02 * max(abs(a), abs(b))


def _valor(cru: str) -> float:
    """Numero escrito em portugues: ponto separa milhar, virgula separa decimal. Aceita 3.14 e 1,234.5."""
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?", cru):
        return float(cru.replace(".", "").replace(",", "."))
    if re.fullmatch(r"-?\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?|-?\d{1,3}(?:,\d{3})+\.\d+", cru):
        return float(cru.replace(",", ""))
    try:
        return float(cru.replace(",", "."))
    except ValueError:
        return float(re.sub(r"\D", "", cru) or 0)


def _por_extenso(m: re.Match) -> str:
    """"tres milhoes e duzentos mil" -> 3200000. "um" e "uma" sozinhos sao artigo; "mil" e "bi" ficam."""
    ps = [p for p in m[0].split() if p != "e"]
    if ps in (["um"], ["uma"], ["mi"], ["bi"]) or all(p in _ESCALA for p in ps) and ps != ["mil"]:
        return m[0]
    total = parte = 0.0
    for p in ps:
        if p in _ESCALA:
            total, parte = total + (parte or 1) * _ESCALA[p], 0.0
        else:
            parte += _PALAVRA[p]
    return str(int(total + parte))


def numeros(texto: str) -> list[Numero]:
    t = re.sub(r"(?<=\d) (?=\d{3}\b)", ".", norm(texto).replace("°", " "))      # "299 792 km/s"
    t = re.sub(r"(\d)\s+(%s)\b" % "|".join(_ESCALA), r"\1\2", t)                  # "3 milhoes" nao passa pelo extenso
    t = _EXTENSO.sub(_por_extenso, t)
    achados = []
    for m in _NUMERO.finditer(t):
        grandeza, fator = _UNIDADES.get(m[3] or "", ("", 1))
        valor = _valor(m[1]) * _ESCALA.get(m[2] or "", 1)
        achados.append(Numero(valor * fator, grandeza, f"{valor:.6f}"))
    return achados


# ── Nomes ────────────────────────────────────────────────────────────────────
_LIGA = r"(?:d[aeo]s?|di|del|von|van|der|la|le|al)"
_MAI = r"[A-ZÀ-ÖØ-Þ][\w'’À-ÿ-]*\.?"
_NOME = re.compile(rf"{_MAI}(?:\s+(?:{_LIGA}\s+)*{_MAI})*")
_TITULO = frozenset("""dom d dr dra sir rei rainha papa santo santa sao presidente imperador general marechal professor senhor
sr sra irmaos engenheiro fisico quimico escritor pintor inventor cientista o a os as um uma foi e ele ela em no na nos nas de do da dos
das segundo conforme por para sim nao quem que quando onde qual isso este esta esse essa foram era ha sua seu ao aos com sem mais atualmente
resposta oficialmente acredita aproximadamente cerca provavelmente certamente claro friday lei artigo decreto versao constituicao codigo
mas ou entre desde ate depois antes embora existem tem tambem ainda nasceu morreu nenhum nenhuma""".split())


def nomes(texto: str) -> list[tuple[str, ...]]:
    """Nomes proprios sem titulo nem ligacao: "Dom Pedro II" -> ("pedro", "ii")."""
    achados = []
    for m in _NOME.finditer(texto or ""):
        ps = [p for p in re.findall(r"[a-z0-9']+", norm(m[0])) if not re.fullmatch(_LIGA, p)]
        while ps and ps[0] in _TITULO:
            ps.pop(0)
        ps = [p for p in ps if len(p) > 1 or p in ("i", "v", "x")]                # "J. K. Rowling" -> rowling
        if ps and ps[0] not in _MESES:
            achados.append(tuple(ps))
    return achados


def _igual(a: str, b: str) -> bool:
    if re.fullmatch(_ROMANO, a) or re.fullmatch(_ROMANO, b) or min(len(a), len(b)) < 5:
        return a == b
    return SequenceMatcher(None, a, b).ratio() >= .85                          # Gutemberg, Gutenberg


def mesmo_nome(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    curto, longo = sorted((a, b), key=len)
    return all(any(_igual(x, y) for y in longo) for x in curto)


# ── Codigos: lei, artigo e versao sao exatos ─────────────────────────────────
_CODIGO = re.compile(r"\d+(?:\.\d+)*(?:/\d{2,4})?")


def codigos(texto: str) -> list[str]:
    return [re.sub(r"(?<=\d)\.(?=\d{3}(?:\D|$))", "", c).split("/")[0] for c in _CODIGO.findall(norm(texto))]


# ── Tipo do que se pergunta ──────────────────────────────────────────────────
_TIPOS = (
    ("codigo", r"\b(?:qual|quais|que|em que|em qual) (?:e |foi |era )?(?:o |a )?(?:numero d[ae] )?(?:lei|artigo|decreto|versao|porta)\b"),
    ("data", r"\bquando\b|\b(?:que|qual|quais)(?: (?:e|foi))?(?: [oa])? (?:ano|data|dia|mes|seculo|decada)\b"),
    ("numero", r"\bquant[oa]s?\b|\bqual(?: (?:e|foi|era))? [oa] (?:altura|populacao|distancia|velocidade|area|temperatura|"
               r"idade|massa|peso|tamanho|comprimento|extensao|profundidade|densidade|duracao|numero|valor|porcentagem|percentual)\b"),
    ("biografia", r"^quem (?:e|foi|era) (?!(?:o |a )?(?:primeir|ultim|autor|criador|inventor|fundador|president|rei|rainha|lider|dono|pai))"),
    ("nome", r"\bquem\b|\bqual\b.{0,12}\b(?:nome|capital|autor|autora|criador|pais|planeta|rio|moeda)\b"),
)
_TIPOS = tuple((n, re.compile(p)) for n, p in _TIPOS)


def tipo(pergunta: str) -> str:
    t = norm(pergunta)
    return next((n for n, p in _TIPOS if p.search(t)), "")


_VAZIAS = _TITULO | frozenset("sao ser foi pelo pela pelos pelas como seu sua muito mundo ano anos senhor se ate ter teve lhe".split())


def _palavras(t: str) -> list[str]:
    return [p for p in re.findall(r"[a-z0-9]{3,}", norm(t)) if p not in _VAZIAS]


def _mesmas_palavras(a: str, b: str, fora: set[str]) -> bool:
    pa, pb = ([p for p in _palavras(x) if p not in fora] for x in (a, b))
    curta, longa = sorted((pa, pb), key=len)
    if not curta:
        return norm(a) == norm(b)
    comuns = sum(any(_igual(x, y) or x[:5] == y[:5] and len(x) > 5 for y in longa) for x in curta)
    return comuns / len(curta) >= .5


def _bate(a: list, b: list, contido: bool, igual=lambda x, y: x.bate(y)) -> bool:
    """O primeiro fato e a resposta; o resto e detalhe. Basta o principal de um aparecer no outro."""
    return any(igual(a[0], x) for x in b) or not contido and any(igual(b[0], x) for x in a)


def mesmos_fatos(a: str, b: str, pergunta: str = "", contido: bool = False) -> bool:
    """As duas respostas dao o mesmo fato? O que ja estava na pergunta nao conta.
    contido=True: `b` e um trecho de pagina, e basta o fato principal de `a` estar nele."""
    if not (a or "").strip() or not (b or "").strip():
        return False
    qual, fora = tipo(pergunta), set(_palavras(pergunta))
    if qual == "codigo":
        ca, cb = codigos(a), codigos(b)
        if ca and cb:
            return _bate(ca, cb, contido, str.__eq__)
    if qual in ("data", "biografia"):
        da, db = datas(a), datas(b)
        if da and db:
            # "nasceu em 1839 e morreu em 1908" nao confirma 1908 para "quando nasceu"
            return da[0].bate(db[0]) if qual == "data" and not contido else _bate(da, db, contido)
        if (da or db) and qual == "data":
            return False
        if qual == "biografia":
            return _mesmas_palavras(a, b, fora)
    if qual == "numero":
        na, nb = numeros(a), numeros(b)
        if na or nb:
            return bool(na and nb) and _bate(na, nb, contido)
    da_pergunta = nomes(pergunta)
    ma, mb = ([n for n in nomes(x) if not any(mesmo_nome(n, q) for q in da_pergunta) and not set(n) <= fora] for x in (a, b))
    if ma and mb:
        return _bate(ma, mb, contido, mesmo_nome)
    for fatos in (datas, numeros) if not qual else ():
        fa, fb = fatos(a), fatos(b)
        if fa and fb:
            return _bate(fa, fb, contido)
    return _mesmas_palavras(a, b, fora)
