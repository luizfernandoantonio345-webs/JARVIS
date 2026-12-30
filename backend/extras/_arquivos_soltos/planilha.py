"""Planilhas: XLSX e CSV viram tabelas, e a conta e feita aqui, nunca pelo modelo.

Tabela = {"nome", "cab": [colunas], "linhas": [[texto | numero | None]], "cortada": bool}
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

from extras._arquivos_soltos import ArquivoRuim
from services.ferramentas import _MES, _norm

MAX_LINHAS = 50_000
MAX_COLUNAS = 200
MAX_XML = 60_000_000


# ── Ler ──────────────────────────────────────────────────────────────────────

def ler_xml(z: zipfile.ZipFile, nome: str) -> bytes:
    """Uma parte do Office. DOCTYPE nunca aparece num arquivo de verdade: e a bomba de entidades."""
    with z.open(nome) as f:
        dados = f.read(MAX_XML + 1)
    if len(dados) > MAX_XML:
        raise ArquivoRuim("Esse arquivo fica grande demais depois de aberto; não vou ler, senhor.")
    if b"<!DOCTYPE" in dados or b"<!ENTITY" in dados or b"\0" in dados[:200]:
        raise ArquivoRuim("Esse arquivo tem uma estrutura suspeita e não vou abrir, senhor.")
    return dados


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _textos(el) -> str:
    """<si>/<is>: junta os pedacos, menos a leitura fonetica."""
    if _local(el.tag) == "rPh":
        return ""
    return (el.text or "" if _local(el.tag) == "t" else "") + "".join(_textos(f) for f in el)


def _estilos_de_data(z: zipfile.ZipFile, nomes: set[str]) -> set[int]:
    """Indices de estilo que mostram data: na celula, a data e so um numero."""
    if "xl/styles.xml" not in nomes:
        return set()
    raiz = ET.fromstring(ler_xml(z, "xl/styles.xml"))
    datas = {*range(14, 23), *range(45, 48)}
    for el in raiz.iter():
        if _local(el.tag) == "numFmt":
            formato = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", el.get("formatCode", "")).lower()
            if re.search(r"[dy]|m{3}|h", formato):
                datas.add(int(el.get("numFmtId", -1)))
    xfs = next((el for el in raiz if _local(el.tag) == "cellXfs"), [])
    return {i for i, xf in enumerate(xfs) if int(xf.get("numFmtId", 0)) in datas}


def _data(v: float, base1904: bool) -> str | float:
    try:
        d = datetime(1904, 1, 1) + timedelta(days=v) if base1904 else datetime(1899, 12, 30) + timedelta(days=v)
    except (OverflowError, ValueError):
        return v
    if v < 1:
        return f"{d:%H:%M}"
    return f"{d:%d/%m/%Y %H:%M}" if d.hour or d.minute else f"{d:%d/%m/%Y}"


def _indice(ref: str) -> int:
    n = 0
    for c in re.match(r"[A-Z]*", ref or "").group():
        n = n * 26 + ord(c) - 64
    return n - 1


def _celula(c, textos: list[str], datas: set[int], base1904: bool):
    tipo = c.get("t", "n")
    if tipo == "inlineStr":
        return "".join(_textos(f) for f in c) or None
    v = next((f.text for f in c if _local(f.tag) == "v"), None)
    if v is None or v == "":
        return None
    if tipo == "s":
        i = int(v)
        return textos[i] if 0 <= i < len(textos) else None
    if tipo == "b":
        return "sim" if v == "1" else "não"
    if tipo != "n":
        return v
    x = float(v)
    if not math.isfinite(x):
        return None
    return _data(x, base1904) if int(c.get("s", 0)) in datas else x


def ler_xlsx(caminho) -> list[dict]:
    with zipfile.ZipFile(caminho) as z:
        nomes = set(z.namelist())
        textos = [_textos(si) for si in ET.fromstring(ler_xml(z, "xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in nomes else []
        datas = _estilos_de_data(z, nomes)
        livro = ET.fromstring(ler_xml(z, "xl/workbook.xml"))
        base1904 = any(_local(e.tag) == "workbookPr" and e.get("date1904") in ("1", "true") for e in livro)
        alvos = {r.get("Id"): r.get("Target", "") for r in ET.fromstring(ler_xml(z, "xl/_rels/workbook.xml.rels"))}
        tabelas = []
        for s in (e for e in livro.iter() if _local(e.tag) == "sheet"):
            alvo = alvos.get(next((v for k, v in s.attrib.items() if k.endswith("}id")), ""), "")
            parte = alvo.lstrip("/") if alvo.startswith("/") else f"xl/{alvo}"
            if parte not in nomes or "worksheets" not in parte:      # aba so de grafico
                continue
            linhas, cortada = _linhas(ler_xml(z, parte), textos, datas, base1904)
            tabelas.append(_tabela(s.get("name", "Planilha"), linhas, cortada))
    return tabelas


def _linhas(xml: bytes, textos, datas, base1904) -> tuple[list[list], bool]:
    linhas: list[list] = []
    for _, el in ET.iterparse(io.BytesIO(xml)):
        if _local(el.tag) != "row":
            continue
        linha: list = []
        for c in el:
            if _local(c.tag) != "c":
                continue
            i = _indice(c.get("r", "")) if c.get("r") else len(linha)
            if not 0 <= i < MAX_COLUNAS:
                continue
            linha.extend([None] * (i + 1 - len(linha)))
            linha[i] = _celula(c, textos, datas, base1904)
        el.clear()
        if any(x is not None for x in linha):
            if len(linhas) >= MAX_LINHAS:
                return linhas, True
            linhas.append(linha)
    return linhas, False


def ler_csv(texto: str) -> list[dict]:
    amostra = [li for li in texto.splitlines()[:30] if li.strip()]
    if not amostra:
        return []
    sep = max(";\t,|", key=lambda s: (min(li.count(s) for li in amostra[:10]), sum(li.count(s) for li in amostra)))
    linhas, cortada = [], False
    try:
        for li in csv.reader(io.StringIO(texto), delimiter=sep):
            li = [c.strip() or None for c in li[:MAX_COLUNAS]]
            if any(li):
                if len(linhas) >= MAX_LINHAS:
                    cortada = True
                    break
                linhas.append(li)
    except csv.Error:
        return []
    return [_tabela("", linhas, cortada)]


def _letra(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _tabela(nome: str, linhas: list[list], cortada: bool) -> dict:
    """Acha a linha de titulos (pode haver um nome de relatorio acima dela)."""
    largura = max((len(li) for li in linhas), default=0)
    linhas = [li + [None] * (largura - len(li)) for li in linhas]
    cheias = [sum(x is not None for x in li) for li in linhas[:30]]
    topo = -1
    for i, li in enumerate(linhas[:15]):
        com = [x for x in li if x is not None]
        if len(com) >= 0.6 * max(cheias) and all(isinstance(x, str) and _numero(x) is None and not _mes_de(x) for x in com):
            topo = i
            break
    cab = [str(x).strip() if x is not None else _letra(j) for j, x in enumerate(linhas[topo])] if topo >= 0 else [
        _letra(j) for j in range(largura)]
    return {"nome": nome, "cab": cab, "linhas": linhas[topo + 1:], "cortada": cortada}


# ── Numeros ──────────────────────────────────────────────────────────────────

_NUM = re.compile(r"\(?[-+]?\s*(?:R\$|US\$|\$|€)?\s*[-+]?(\d[\d.,]*)\s*%?\)?")


def _numero(x, br: bool | None = None) -> float | None:
    """'R$ 1.234,56' -> 1234.56. `br`: a virgula e o decimal desta coluna."""
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x or "").replace("\u00a0", " ").strip()
    m = _NUM.fullmatch(s)
    if not m:
        return None
    n = m.group(1)
    if br is None:
        br = _estilo_br([s]) is not False
    n = n.replace(".", "").replace(",", ".") if br else n.replace(",", "")
    try:
        v = float(n)
    except ValueError:
        return None
    return -v if "-" in s or s.startswith("(") else v


def _estilo_br(textos: list[str]) -> bool | None:
    """1.234,5 (True), 1,234.5 (False) ou sem como saber (None)."""
    for s in textos:
        m = _NUM.fullmatch(s.strip())
        if not m:
            continue
        n = m.group(1)
        if "," in n and "." in n:
            return n.rfind(",") > n.rfind(".")
        if re.search(r",\d{1,2}$|,\d{4,}$|\.\d{3}\.", n):
            return True
        if re.search(r"\.\d{1,2}$|\.\d{4,}$|,\d{3},", n):
            return False
    return None


def numeros(t: dict, col: int) -> list[float | None]:
    vals = [li[col] for li in t["linhas"]]
    br = _estilo_br([v for v in vals if isinstance(v, str)])
    return [_numero(v, br is not False) for v in vals]


def numericas(t: dict) -> list[int]:
    """Colunas de valor. Codigo, telefone e ano sao numeros, mas somar nao faz sentido."""
    saida = []
    for j, nome in enumerate(t["cab"]):
        cheias = sum(li[j] is not None for li in t["linhas"])
        ns = sum(n is not None for n in numeros(t, j)) if cheias else 0
        if ns and ns >= 0.6 * cheias and not re.search(r"\b(?:id|codigo|cod|cpf|cnpj|cep|telefone|celular|ano|matricula)\b", _norm(nome)):
            saida.append(j)
    return saida


def fmt(x: float) -> str:
    x = round(x, 6)
    s = f"{x:,.0f}" if x == int(x) else f"{x:,.2f}" if abs(round(x, 2) - x) < 1e-6 else f"{x:,.4f}"
    return s.translate(str.maketrans(",.", ".,"))


def mostrar(x) -> str:
    return "" if x is None else fmt(x) if isinstance(x, (int, float)) else str(x)


# ── Contas pedidas ───────────────────────────────────────────────────────────

_CONTAR = re.compile(r"\bquant[ao]s (?:linhas|registros|itens)\b|\b(?:total|numero) de (?:linhas|registros|itens)\b")
_OPS = (("media", re.compile(r"\bmedia\b")),
        ("maior", re.compile(r"\b(?:maior|maximo|mais (?:alto|alta|car[oa]))\b")),
        ("menor", re.compile(r"\b(?:menor|minimo|mais (?:baix[oa]|barat[oa]))\b")),
        ("soma", re.compile(r"\b(?:total|totais|som[ae]r?|somatorio|somando|quanto (?:da|deu|foi|gast\w+|custou))\b")))
_LINHA_TOTAL = re.compile(r"(?:sub ?)?total(?: geral| do mes| final| do ano)?\W*|soma\W*")
_SOBRA = set("a o as os um uma de da do das dos em na no nas nos e ou qual quais quanto que deu da foi e the me diz diga fala mostra calcula "
             "calcule quero saber coluna colunas planilha tabela arquivo anexo csv excel aba valor valores toda todas todo todos inteira "
             "por favor friday jarvis ai isso esse essa desse dessa desta deste nesse nessa sao geral ter tem para pra mim meu minha".split())


def _st(w: str) -> str:
    return re.sub(r"(?<=[rz])es$|(?<=\w{3})s$", "", w)


def _palavras(t: str) -> list[str]:
    return [_st(w) for w in re.findall(r"\w+", _norm(t))]


def _posicao(frase: list[str], texto: list[str]) -> int:
    n = len(frase)
    return next((i for i in range(len(texto) - n + 1) if texto[i:i + n] == frase), -1) if n else -1


def _achar_coluna(cab: list[str], pergunta: str) -> tuple[int, list[str]]:
    """(coluna, palavras que sobraram). Depois da palavra "coluna" vale o nome que vier primeiro."""
    ws = _palavras(pergunta)
    k = next((i for i, w in enumerate(ws) if w == "coluna"), -1)
    nomes = [_palavras(re.sub(r"\(.*?\)", " ", c)) or _palavras(c) for c in cab]      # "Valor (R$)" e a coluna valor
    if k >= 0:
        depois = ws[k + 1:]
        while depois and depois[0] in ("de", "do", "da", "o", "a") and not any(n[:1] == depois[:1] for n in nomes if len(depois) == 1):
            depois = depois[1:]
        certos = [j for j, n in enumerate(nomes) if n and depois[:len(n)] == n]
        if certos:
            j = max(certos, key=lambda j: len(nomes[j]))
            unidade = _palavras(cab[j])[len(nomes[j]):]
            return j, ws[:k] + [w for w in depois[len(nomes[j]):] if w not in unidade]
        parecidos = [j for j, n in enumerate(nomes) if depois and len(depois[0]) > 2 and depois[0] in n]
        if len(parecidos) == 1:                  # "coluna valor" quando so existe "Valor pago"
            return parecidos[0], ws[:k] + [w for w in depois if w not in nomes[parecidos[0]]]
        letra = depois[0] if depois else ""
        j = _indice(letra.upper()) if re.fullmatch(r"[a-z]{1,2}", letra) else -1
        return (j, ws[:k] + depois[1:]) if 0 <= j < len(cab) else (-1, ws)
    ops = re.compile(r"total|soma|media|maior|menor")
    achados = [(ops.fullmatch(" ".join(n)) is None, len(n), -j) for j, n in enumerate(nomes)
               if len("".join(n)) > 1 and _posicao(n, ws) >= 0]
    if not achados:
        return -1, ws
    j = -max(achados)[2]
    i = _posicao(nomes[j], ws)
    return j, ws[:i] + ws[i + len(nomes[j]):]


def _mes_de(x) -> int:
    m = re.match(r"(?:\d{1,2}/(\d{1,2})/\d{2,4}|\d{4}-(\d{2})-\d{2})\b", x) if isinstance(x, str) else None
    return int(m.group(1) or m.group(2)) if m else 0


def _filtrar(t: dict, col: int, sobra: list[str]) -> tuple[list[int], list[str], list[str]]:
    """(linhas, filtros entendidos, palavras sem explicacao)."""
    idx = [i for i, li in enumerate(t["linhas"])
           if not _LINHA_TOTAL.fullmatch(_norm(str(next((x for x in li if x is not None), ""))))]
    ditos = []
    sobra = [w for w in sobra if w not in _SOBRA]
    for j, nome in enumerate(t["cab"]):
        if j == col or not sobra:
            continue
        valores = {}
        for i in idx:
            v = t["linhas"][i][j]
            if isinstance(v, str) and len(v) < 60:
                valores.setdefault(tuple(_palavras(v)), v)
        casou = max((k for k in valores if k and len("".join(k)) > 1 and _posicao(list(k), sobra) >= 0), key=len, default=None)
        if casou:
            idx = [i for i in idx if isinstance(t["linhas"][i][j], str) and tuple(_palavras(t["linhas"][i][j])) == casou]
            p = _posicao(list(casou), sobra)
            sobra = [w for w in sobra[:p] + sobra[p + len(casou):] if w not in _palavras(nome)]
            ditos.append(f"{nome} = {valores[casou]}")
    mes = next((w for w in sobra if w in _MES), "")
    if mes:
        j = next((j for j in range(len(t["cab"])) if any(_mes_de(t["linhas"][i][j]) for i in idx[:50])), -1)
        if j >= 0:
            idx = [i for i in idx if _mes_de(t["linhas"][i][j]) == _MES[mes]]
            sobra = [w for w in sobra if w not in (mes, "mes")]
            ditos.append(f"{t['cab'][j]} em {'março' if mes == 'marco' else mes}")
    return idx, ditos, sobra


def calcular(tabelas: list[dict], pergunta: str) -> tuple[str, str] | None:
    """(card, fala) de "qual o total da coluna valor?", ou None se nao e conta."""
    t = _norm(pergunta)
    alvo = [x for x in tabelas if x["nome"] and re.search(rf"\baba {re.escape(_norm(x['nome']))}\b", t)]
    if alvo:
        t = t.replace(f"aba {_norm(alvo[0]['nome'])}", " ")
    escolhidas = alvo or [x for x in tabelas if x["linhas"]]
    if not escolhidas:
        return None
    if re.search(r"\bquais\b.*\babas\b|\bquantas abas\b", t):
        nomes = [x["nome"] or "única" for x in tabelas]
        return (f"{len(nomes)} aba(s):\n" + "\n".join(f"- {n}" for n in nomes),) * 2
    if re.search(r"\b(?:quais|que)\b.*\bcolunas\b|\bquantas colunas\b", t):
        x = escolhidas[0]
        return (f"{len(x['cab'])} colunas: " + ", ".join(x["cab"]) + ".",) * 2
    if _CONTAR.search(t):
        n = len(_filtrar(escolhidas[0], -1, [])[0])
        txt = f"São {fmt(n)} linhas{_na_aba(escolhidas[0], tabelas)}, sem contar o título."
        return txt + _corte(escolhidas[0]), txt
    op = next((o for o, rx in _OPS if rx.search(t)), "")
    if not op:
        return None
    sem_op = next(rx for o, rx in _OPS if o == op).sub(" ", t, count=1)
    achadas = [(x, *_achar_coluna(x["cab"], frase)) for frase in (sem_op, t) for x in escolhidas]
    achadas = [(x, j, s) for x, j, s in achadas if j >= 0 and any(n is not None for n in numeros(x, j))]
    if achadas:
        x, col, sobra = achadas[0]
        outras = [y["nome"] for y, j, _ in achadas[1:] if y is not x and y["cab"][j] == x["cab"][col]]
    else:
        x, outras = escolhidas[0], []
        nums = numericas(x)
        _, ditos, resto = _filtrar(x, -1, _palavras(sem_op))
        if "coluna" in t.split():
            return _qual_coluna(x, "Não achei essa coluna")
        if resto or not nums:
            return None
        if len(nums) > 1:
            return _qual_coluna(x, "De qual coluna, senhor?")
        col, sobra = nums[0], _palavras(sem_op)
    return _conta(x, tabelas, op, col, sobra, list(dict.fromkeys(outras)))


def _qual_coluna(x: dict, frase: str) -> tuple[str, str]:
    nomes = [x["cab"][j] for j in numericas(x)]
    if not nomes:
        return (f"{frase.rstrip('.')}. Não achei coluna de números nesse arquivo.",) * 2
    return (f"{frase.rstrip('.')}{'' if frase.endswith('?') else '.'} Com números, há: {', '.join(nomes[:12])}.",) * 2


def _na_aba(x: dict, tabelas: list[dict]) -> str:
    return f" na aba {x['nome']}" if len(tabelas) > 1 and x["nome"] else ""


def _corte(x: dict) -> str:
    return f"\nAtenção: a planilha é grande; li só as primeiras {fmt(MAX_LINHAS)} linhas." if x["cortada"] else ""


def _conta(x: dict, tabelas: list[dict], op: str, col: int, sobra: list[str], outras: list[str]) -> tuple[str, str]:
    idx, ditos, resto = _filtrar(x, col, sobra)
    todos = numeros(x, col)
    pares = [(todos[i], i) for i in idx if todos[i] is not None]
    nome, onde = x["cab"][col], _na_aba(x, tabelas) + (f" ({', '.join(ditos)})" if ditos else "")
    if not pares:
        return (f"Não achei números na coluna {nome}{onde}, senhor.",) * 2
    vals = [v for v, _ in pares]
    notas = [f"Conta feita com {fmt(len(vals))} linha{'s' if len(vals) > 1 else ''}."]
    if op in ("soma", "media"):
        r = math.fsum(vals) / (len(vals) if op == "media" else 1)
        frase = f"{'O total' if op == 'soma' else 'A média'} da coluna {nome}{onde} é {fmt(round(r, 2) if op == 'media' else r)}."
    else:
        r, i = (max if op == "maior" else min)(pares, key=lambda p: p[0])
        frase = f"O {op} valor da coluna {nome}{onde} é {fmt(r)}."
        notas = ["Linha: " + " | ".join(f"{c}: {mostrar(v)}" for c, v in zip(x["cab"], x["linhas"][i]) if v is not None)[:400]]
    if (vazias := sum(x["linhas"][i][col] is not None for i in idx) - len(vals)):
        notas.append(f"{vazias} célula(s) sem número ficaram de fora.")
    if len(x["linhas"]) > len(_filtrar(x, col, [])[0]):
        notas.append("A linha de total da própria planilha ficou fora da conta.")
    if resto:
        notas.append(f"Não achei “{' '.join(resto)}” como filtro: a conta não separa por isso.")
        frase = frase[:-1] + f", sem separar por “{' '.join(resto)}”."
    if outras:
        notas.append(f"A coluna também existe em: {', '.join(outras[:6])}. Diga “na aba ...” para trocar.")
    return frase + "\n" + "\n".join(notas) + _corte(x), frase


# ── Para o modelo ler ────────────────────────────────────────────────────────

def _em_linha(x: dict, li: list) -> str:
    return " | ".join(f"{c}: {mostrar(v)}" for c, v in zip(x["cab"], li) if v is not None)


def descrever(tabelas: list[dict], pergunta: str = "", limite: int = 6000) -> str:
    """Resumo com as contas prontas, as primeiras linhas e as que citam a pergunta."""
    procura = {w for w in _palavras(pergunta) if len(w) > 2 and w not in _SOBRA}
    saida = []
    cota = limite // max(1, min(len(tabelas), 6))
    for x in tabelas[:6]:
        idx = _filtrar(x, -1, [])[0]
        partes = [f"ABA {x['nome']}: " if x["nome"] else "TABELA: ", f"{len(idx)} linhas. Colunas: {', '.join(x['cab'][:40])}."]
        for j in numericas(x)[:12]:
            ns = numeros(x, j)
            vals = [ns[i] for i in idx if ns[i] is not None]
            if vals:
                partes.append(f"\n{x['cab'][j]}: soma {fmt(math.fsum(vals))}, média {fmt(round(math.fsum(vals) / len(vals), 2))}, "
                              f"menor {fmt(min(vals))}, maior {fmt(max(vals))}")
        citam = [i for i in idx if procura & set(_palavras(" ".join(str(v) for v in x["linhas"][i] if isinstance(v, str))))][:40] if procura else []
        for titulo, quais in (("Linhas que citam a pergunta", citam), ("Primeiras linhas", idx[:12])):
            if quais:
                partes.append(f"\n{titulo}:\n" + "\n".join(_em_linha(x, x["linhas"][i])[:300] for i in quais))
        saida.append("".join(partes)[:cota])
    if len(tabelas) > 6:
        saida.append(f"(há mais {len(tabelas) - 6} abas)")
    return "\n\n".join(saida)
