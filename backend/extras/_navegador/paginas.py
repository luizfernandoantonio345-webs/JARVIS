"""Acompanhar paginas: preco que cai, pagina ou vaga que muda.

    ler -> comparar com a leitura anterior -> um aviso por mudanca -> espera

Erro ou 429 dobra a espera (ate um dia, ou o que o site pedir). Site que nao permite
e avisado uma vez e sai da lista. Texto que muda precisa continuar la na leitura
seguinte: propaganda e contador trocam a cada visita e nao sao novidade.
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import time
import urllib.parse
from datetime import datetime

import extras
from extras._navegador import precos, rede
from services.ferramentas import _norm, sem_ordens

log = logging.getLogger("jarvis.extras.navegador")

MAX_PAGINAS = 20
MINIMO_MIN = 30
MAX_ESPERA_S = 24 * 3600
DESISTE_EM = 10               # erros seguidos
POR_RODADA = 4
_CRIAR = ("CREATE TABLE IF NOT EXISTS paginas (id INTEGER PRIMARY KEY, url TEXT UNIQUE, tipo TEXT, nome TEXT, alvo INTEGER, "
          "intervalo INTEGER, preco INTEGER, avisado INTEGER, base TEXT, novo TEXT, falhas INTEGER DEFAULT 0, "
          "proxima REAL, criada REAL)")
_COLUNAS = "id,url,tipo,nome,alvo,intervalo,preco,avisado,base,novo,falhas,proxima"


def _banco():
    return extras.banco("navegador", _CRIAR)


def intervalo_min(pedido: int | None = None) -> int:
    try:
        padrao = int(os.getenv("JARVIS_PAGINAS_MIN") or 60)
    except ValueError:
        padrao = 60
    return max(MINIMO_MIN, min(7 * 1440, pedido or padrao))


def lista() -> list[dict]:
    with _banco() as c:
        return [dict(zip(_COLUNAS.split(","), li)) for li in c.execute(f"SELECT {_COLUNAS} FROM paginas ORDER BY id")]


def site(url: str) -> str:
    h = urllib.parse.urlsplit(url).hostname or url
    return h[4:] if h.startswith("www.") else h


def _apelido(p: dict) -> str:
    return f"{p['nome']} ({site(p['url'])})" if p["nome"] else site(p["url"])


def _nome(titulo: str) -> str:
    """O titulo vai para a tela e para a voz: curto, sem link e sem ordem."""
    t = re.sub(r"https?://\S+|www\.\S+|[*_`#<>\[\]|]", " ", titulo.replace("\n", " "))
    t = re.sub(r"\s+", " ", t).strip()
    return "" if sem_ordens(t) != t else t[:60].rstrip()


# ── O que conta como mudanca ─────────────────────────────────────────────────

_VOLATIL = re.compile(r"r\$ ?[\d.,]+|\b\d{1,2}[:h]\d{2}\b|\bh[aá] (?:\d+|uma?|poucos?|alguns?) \w+|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\b\d[\d.,]*\b")


def _estavel(linha: str) -> str:
    """Sem hora, data e contador, que mudam sozinhos. Preco fica."""
    return _VOLATIL.sub(lambda m: m.group(0) if m.group(0).startswith("r$") else "#", _norm(linha)).strip()[:200]


_VAGA_FECHOU = re.compile(r"(?:vaga|inscric\w+|processo seletivo|candidaturas?|oportunidade|job)[^.\n]{0,40}\b(?:encerrad|expirad|fechad|preenchid|closed|expired)|"
                          r"nao (?:esta )?(?:mais )?(?:aceita\w*|recebe\w*) (?:mais )?candidatur|no longer accepting")


def linhas_de(texto: str) -> list[str]:
    saida = (_estavel(li) for li in texto.split("\n")[:3000])
    return list(dict.fromkeys(li for li in saida if len(li) >= 12 and re.search(r"[a-z]{3}", li)))[:600]


def _original(texto: str, linha: str) -> str:
    return next((li for li in texto.split("\n") if _estavel(li) == linha), linha)


def _mudou(p: dict, texto: str) -> tuple[str | None, dict]:
    """(aviso ou None, campos a gravar). So avisa do que ficou por duas leituras."""
    agora, base = linhas_de(texto), json.loads(p["base"] or "[]")
    if p["tipo"] == "vaga" and p["avisado"] != 1 and _VAGA_FECHOU.search(_norm(texto)):
        return "a vaga parece encerrada", {"base": json.dumps(agora), "novo": "", "avisado": 1}
    entrou, saiu = [x for x in agora if x not in base], [x for x in base if x not in agora]
    antes = json.loads(p["novo"] or "{}")
    ficou = [x for x in entrou if x in antes.get("entrou", [])]
    sumiu = [x for x in saiu if x in antes.get("saiu", [])]
    if ficou or sumiu:
        # o texto e do site: so um trecho, entre aspas, e nunca uma ordem
        trecho = _nome(_original(texto, ficou[0])) if ficou else ""
        aviso = f"a página mudou; agora diz “{trecho}”" if trecho else "a página mudou"
        return aviso, {"base": json.dumps(agora), "novo": ""}
    return None, {"novo": json.dumps({"entrou": entrou, "saiu": saiu}) if entrou or saiu else ""}


def _preco_mudou(p: dict, novo: int) -> tuple[str | None, dict]:
    campos = {"preco": novo}
    if p["alvo"]:
        if novo > p["alvo"]:
            return None, {**campos, "avisado": None}          # subiu de novo: a proxima queda e outra novidade
        if p["avisado"] and novo >= p["avisado"]:
            return None, campos
        return f"o preço caiu para {precos.reais(novo)}, dentro dos {precos.reais(p['alvo'])} que o senhor pediu", {**campos, "avisado": novo}
    if p["preco"] and novo != p["preco"]:
        return f"o preço {'caiu' if novo < p['preco'] else 'subiu'} de {precos.reais(p['preco'])} para {precos.reais(novo)}", campos
    return None, campos


# ── Pedidos do Senhor ────────────────────────────────────────────────────────

def acompanhar(url: str, tipo: str = "pagina", alvo: int | None = None, minutos: int | None = None) -> tuple[str, str]:
    """Le a pagina agora e so entra na lista se deu para ler."""
    atuais = lista()
    ja = next((p for p in atuais if p["url"] == url), None)
    if not ja and len(atuais) >= MAX_PAGINAS:
        return (f"Já acompanho {MAX_PAGINAS} páginas, que é o limite, senhor. Me peça para parar alguma antes.",) * 2
    try:
        pag = rede.ler(url)
    except rede.Falha as e:
        return (f"Não vou conseguir acompanhar, senhor: {e}.",) * 2
    nome, preco, base = _nome(pag.titulo), None, ""
    if tipo == "preco":
        p = precos.preco_de(pag)
        if not p:
            return ("Li a página, mas não achei um preço claro nela, senhor (algumas lojas só mostram pelo navegador). Não estou acompanhando.",) * 2
        preco = p.centavos
        if alvo and preco <= alvo:
            return (f"Já está em {p.texto()} agora, senhor, dentro dos {precos.reais(alvo)}. Não precisei acompanhar.",) * 2
    else:
        base = json.dumps(linhas_de(pag.texto))
        if base == "[]":
            return ("Essa página quase não tem texto sem o navegador aberto, senhor; eu não perceberia a mudança. Não estou acompanhando.",) * 2
        if tipo == "vaga" and _VAGA_FECHOU.search(_norm(pag.texto)):
            return ("Li a página e a vaga já parece encerrada, senhor. Não estou acompanhando.",) * 2
    cada = intervalo_min(minutos)
    with _banco() as c:
        c.execute("INSERT OR REPLACE INTO paginas (id,url,tipo,nome,alvo,intervalo,preco,base,novo,falhas,proxima,criada) "
                  "VALUES (?,?,?,?,?,?,?,?,'',0,?,?)",
                  (ja["id"] if ja else None, url, tipo, nome, alvo, cada, preco, base, time.time() + cada * 60, time.time()))
    quem = _apelido({"nome": nome, "url": url})
    de_quanto = f"a cada {cada} minutos" if cada % 60 else "a cada hora" if cada == 60 else f"a cada {cada // 60} horas"
    if minutos and minutos < MINIMO_MIN:
        de_quanto += " (menos que isso incomoda o site)"
    if tipo == "preco":
        quando = f"quando cair para {precos.reais(alvo)} ou menos" if alvo else "quando o preço mudar"
        txt = f"Acompanhando {quem}: está em {precos.reais(preco)} agora. Olho {de_quanto} e aviso {quando}."
        return txt, f"Certo, senhor. Está em {precos.reais(preco)} agora; aviso {quando}."
    o_que = "se a vaga mudar ou encerrar" if tipo == "vaga" else "quando mudar"
    return f"Acompanhando {quem}. Olho {de_quanto} e aviso {o_que}.", f"Certo, senhor. Aviso {o_que}."


def achar(palavras: str) -> list[dict]:
    """As paginas da lista que tem todas estas palavras no nome ou no endereco."""
    termos = [w for w in re.findall(r"\w+", _norm(palavras)) if len(w) > 2]
    return [p for p in lista() if all(w in _norm(f"{p['nome']} {p['url']}") for w in termos)] if termos else []


def parar(url: str = "", palavras: str = "", todas: bool = False) -> tuple[str, str]:
    ps = lista()
    if not ps:
        return ("Não estou acompanhando nenhuma página, senhor.",) * 2
    termos = palavras.strip()
    if todas:
        alvo = ps
    elif url:
        alvo = [p for p in ps if p["url"] == url]
    elif termos:
        alvo = achar(palavras)
    else:
        alvo = ps if len(ps) == 1 else []
    if not alvo:
        return (("Essa página não está na lista. " if url or termos else "Qual delas, senhor? ") + _enumerar(ps),
                "Qual delas, senhor? Mostrei a lista na tela.")
    with _banco() as c:
        c.executemany("DELETE FROM paginas WHERE id=?", [(p["id"],) for p in alvo])
    txt = f"Parei de acompanhar {_apelido(alvo[0])}." if len(alvo) == 1 else f"Parei de acompanhar {len(alvo)} páginas."
    return txt, txt


def _enumerar(ps: list[dict]) -> str:
    linhas = []
    for p in ps:
        extra = {"vaga": "vaga", "pagina": "mudanças"}.get(p["tipo"]) or (
            f"está em {precos.reais(p['preco'])}" + (f", aviso em {precos.reais(p['alvo'])}" if p["alvo"] else ""))
        problema = " · o site não respondeu na última vez" if p["falhas"] else ""
        linhas.append(f"- {_apelido(p)}: {extra} · próxima leitura {datetime.fromtimestamp(p['proxima']):%d/%m %H:%M}{problema}\n  {p['url']}")
    return f"Acompanho {len(ps)} página{'s' if len(ps) > 1 else ''}:\n" + "\n".join(linhas)


def mostrar() -> tuple[str, str]:
    ps = lista()
    if not ps:
        return ("Não estou acompanhando nenhuma página, senhor.",) * 2
    return _enumerar(ps), f"Acompanho {len(ps)} página{'s' if len(ps) > 1 else ''}, senhor. A lista está na tela."


# ── O laco ───────────────────────────────────────────────────────────────────

def _gravar(ident: int, **campos) -> None:
    with _banco() as c:                          # UPDATE: se o Senhor mandou parar no meio, nao volta
        c.execute(f"UPDATE paginas SET {','.join(k + '=?' for k in campos)} WHERE id=?", (*campos.values(), ident))


def _tirar(ident: int) -> None:
    with _banco() as c:
        c.execute("DELETE FROM paginas WHERE id=?", (ident,))


def _existe(ident: int) -> bool:
    with _banco() as c:
        return c.execute("SELECT 1 FROM paginas WHERE id=?", (ident,)).fetchone() is not None


def _uma(p: dict) -> None:
    agora = time.time()
    seguinte = agora + p["intervalo"] * 60 * random.uniform(1.0, 1.1)       # sem hora redonda para todas
    try:
        pag = rede.ler(p["url"])
        if p["tipo"] == "preco":
            achado = precos.preco_de(pag)
            if not achado:
                raise rede.Falha("o preço sumiu da página")
            aviso, campos = _preco_mudou(p, achado.centavos)
        else:
            aviso, campos = _mudou(p, pag.texto)
    except rede.Falha as e:
        falhas = p["falhas"] + 1
        desiste = e.definitiva or falhas >= DESISTE_EM or (e.sumiu and falhas >= 2)
        if desiste and _existe(p["id"]) and extras.avisar(f"Senhor, parei de acompanhar {_apelido(p)}: {e}."):
            _tirar(p["id"])
            return
        espera = min(MAX_ESPERA_S, p["intervalo"] * 60 * 2 ** min(falhas, 10))
        _gravar(p["id"], falhas=falhas, proxima=agora + max(espera, e.espera))
        return
    if aviso and (not _existe(p["id"]) or not extras.avisar(f"Senhor, {_apelido(p)}: {aviso}.")):
        # ninguem para ouvir: guarda tudo como estava e tenta de novo na proxima
        _gravar(p["id"], falhas=0, proxima=seguinte)
        return
    _gravar(p["id"], falhas=0, proxima=seguinte, **campos)


def rodada() -> int:
    """Le as paginas que venceram, uma de cada vez. -> quantas leu."""
    from extras import iniciativa
    if iniciativa._silencio(time.time()):        # madrugada: le e avisa de manha
        return 0
    vencidas = [p for p in lista() if p["proxima"] <= time.time()][:POR_RODADA]
    for p in vencidas:
        try:
            _uma(p)
        except Exception as e:                   # uma pagina estranha nao para as outras
            log.warning("[NAVEGADOR] %s: %s", site(p["url"]), type(e).__name__)
            _gravar(p["id"], falhas=p["falhas"] + 1, proxima=time.time() + MAX_ESPERA_S)
    return len(vencidas)
