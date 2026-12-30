"""Le uma pagina PUBLICA de vaga e tira dela so o que esta escrito.

Respeita o robots.txt, se apresenta como programa (nao finge ser navegador) e
desiste diante de login, captcha ou recusa: esse site e pulado, nunca contornado.
"""
from __future__ import annotations

import html as _html
import json
import logging
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date

import httpx

from services import internet
from services.ferramentas import _norm, sem_ordens

from .encaixe import modalidade, niveis, tecnologias

log = logging.getLogger("jarvis.vagas")

AGENTE = "FridayAssistente/1.0 (assistente pessoal; leitura de vagas publicas)"
MAX_TEXTO = 8000
_robos: dict[str, tuple[float, list[tuple[bool, str]] | None]] = {}
_trava = threading.Lock()


class Pulado(Exception):
    """O site nao permite (ou nao deu para ler). A mensagem diz por que."""


# ── Baixar com educacao ──────────────────────────────────────────────────────

def _pegar(url: str) -> tuple[int, str, str]:
    """(status, para onde manda, corpo). Um passo so: quem chama confere cada endereco."""
    with httpx.Client(timeout=internet.TIMEOUT_S, headers={"User-Agent": AGENTE, "Accept-Language": "pt-BR,pt;q=0.9"},
                      follow_redirects=False) as c, c.stream("GET", url) as r:
        if r.is_redirect:
            return r.status_code, urllib.parse.urljoin(url, r.headers.get("location", "")), ""
        buf = bytearray()
        for parte in r.iter_bytes():
            buf.extend(parte)
            if len(buf) > internet.MAX_BYTES:
                break
        return r.status_code, "", buf.decode(r.encoding or "utf-8", errors="replace")


def _regras(robots: str) -> list[tuple[bool, str]]:
    """As regras que valem para nos: as do grupo com o nosso nome, senao as do '*'."""
    grupos: dict[str, list[tuple[bool, str]]] = {}
    nomes: list[str] = []
    em_regras = False
    for li in robots.splitlines():
        chave, _, valor = li.split("#")[0].partition(":")
        chave, valor = chave.strip().lower(), valor.strip()
        if chave == "user-agent":
            nomes = [valor.lower()] if em_regras or not nomes else nomes + [valor.lower()]
            em_regras = False
            grupos.setdefault(valor.lower(), [])
        elif chave in ("allow", "disallow"):
            em_regras = True
            for n in nomes:
                if valor:
                    grupos[n].append((chave == "allow", valor))
    return next((g for n, g in grupos.items() if n != "*" and n and n in AGENTE.lower()), grupos.get("*", []))


def permitido(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    raiz = f"{p.scheme}://{p.netloc}"
    with _trava:
        guardado = _robos.get(raiz)
    if not guardado or time.time() - guardado[0] > 3600:
        try:
            alvo = raiz + "/robots.txt"
            for _ in range(4):
                if not internet.endereco_publico(alvo):
                    return False
                status, vai, corpo = _pegar(alvo)
                if not vai:
                    break
                alvo = vai
            # sem o arquivo = liberado; recusa ou erro do servidor = nao arrisca
            regras = _regras(corpo) if status == 200 else [] if status in (404, 410) else None
        except (httpx.HTTPError, ValueError):
            regras = None
        with _trava:
            _robos[raiz] = guardado = (time.time(), regras)
    if guardado[1] is None:
        return False
    caminho = (p.path or "/") + (f"?{p.query}" if p.query else "")
    melhor, pode = -1, True
    for libera, regra in guardado[1]:
        rx = re.escape(regra).replace(r"\*", ".*")
        rx = rx[:-2] + "$" if rx.endswith(r"\$") else rx
        if re.match(rx, caminho) and (len(regra) > melhor or (len(regra) == melhor and libera)):
            melhor, pode = len(regra), libera
    return pode


_MURO = re.compile(r"captcha|verifique que voce (?:e|nao e)|are you (?:a )?human|just a moment|access denied|acesso negado|"
                   r"faca (?:o )?login para (?:ver|continuar|acessar)|(?:sign|log) in to (?:view|continue)|entre para ver")


def baixar(url: str) -> tuple[str, str]:
    """-> (endereco final, html). Levanta Pulado."""
    for _ in range(4):
        if not internet.endereco_publico(url):
            raise Pulado("endereço que eu não abro")
        if not permitido(url):
            raise Pulado("o site não permite leitura automática")
        try:
            status, vai, corpo = _pegar(url)
        except (httpx.HTTPError, ValueError) as e:
            raise Pulado("o site não respondeu") from e
        if vai:
            url = vai
            continue
        if status in (404, 410):
            raise Pulado("a página não existe mais")
        if status >= 400:
            raise Pulado("o site recusou a leitura")
        titulo = re.search(r"(?is)<title[^>]*>(.*?)</title>", corpo)
        visivel = _norm(internet._strip_html(corpo)[:3000])
        if _MURO.search(_norm(titulo.group(1)) if titulo else "") or (len(visivel) < 1500 and _MURO.search(visivel)):
            raise Pulado("o site pede login ou verificação")
        return url, corpo
    raise Pulado("o site só redireciona")


# ── Extrair ──────────────────────────────────────────────────────────────────

@dataclass
class Vaga:
    titulo: str
    url: str
    empresa: str = ""
    local: str = ""
    modalidade: str = ""
    niveis: list[str] = field(default_factory=list)
    requisitos: list[str] = field(default_factory=list)
    desejaveis: list[str] = field(default_factory=list)
    data: str = ""                               # AAAA-MM-DD, so se a pagina disser
    texto: str = ""


def curto(x, limite: int = 120) -> str:
    """Uma linha de fora, sem marcacao nem ordem para a assistente."""
    x = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|[`*_#\[\]|<>]", " ", _html.unescape(str(x or "")))).strip(" -–|·,")
    return "" if sem_ordens(x) != x else x[:limite].strip()


def _texto(html: str) -> str:
    texto = ""
    try:
        import trafilatura
        texto = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True) or ""
    except Exception as e:
        log.debug("[VAGAS] trafilatura: %s", e)
    bruto = _html.unescape(internet._strip_html(html))
    return sem_ordens(texto if len(texto) > 400 else bruto)[:MAX_TEXTO]


_OPCIONAL = re.compile(r"^(?:requisitos? |conhecimentos? |itens? )?(?:diferenciais|diferencial|desejave(?:l|is)|desejado|sera um diferencial|nice to have|bonus|pontos? extras?)\b")
_OBRIGA = re.compile(r"^(?:o que (?:esperamos|buscamos|voce precisa|procuramos)|requisitos?|qualificacoes|obrigatorio|pre-?requisitos|must have|requirements|habilidades|conhecimentos)\b")
_OUTRA = re.compile(r"^(?:beneficios?|o que oferecemos|oferecemos|responsabilidades|atividades|sobre (?:a |nos)|quem somos|etapas|local|salario|como se candidatar|vagas (?:semelhantes|parecidas|relacionadas)|outras vagas)\b")


def requisitos(texto: str) -> tuple[list[str], list[str]]:
    """(pedidos, diferenciais). Secao de requisitos manda; sem ela, vale o texto todo."""
    secao, partes = "", {"": [], "obriga": [], "opcional": [], "fora": []}
    for li in texto.split("\n"):
        t = _norm(re.sub(r"^[\W_]+", "", li))
        nova = "opcional" if _OPCIONAL.match(t) else "obriga" if _OBRIGA.match(t) else ""
        if nova and (len(t) < 60 or ":" in t[:60]):
            secao = nova
        elif _OUTRA.match(t) and len(t) < 60:
            secao = "fora" if re.match(r"vagas |outras ", t) else ""
        destino = "opcional" if secao != "fora" and re.search(r"\b(?:diferencial|desejavel|nice to have)\b", t) else secao
        partes[destino].append(li)
    pede = tecnologias("\n".join(partes["obriga"])) or tecnologias("\n".join(partes[""]))
    m = re.search(r"\bingles (?:tecnico|basico|intermediario|avancado|fluente)", _norm("\n".join(partes["obriga"])))
    if m:
        pede.append(m.group(0).replace("ingles", "Inglês").replace("tecnico", "técnico").replace("basico", "básico")
                    .replace("intermediario", "intermediário").replace("avancado", "avançado"))
    return pede, [x for x in tecnologias("\n".join(partes["opcional"])) if x not in pede]


def _jsons(html: str) -> list[dict]:
    achados: list[dict] = []

    def andar(x, fundo=0):
        if fundo > 6:
            return
        if isinstance(x, list):
            for i in x[:100]:
                andar(i, fundo + 1)
        elif isinstance(x, dict):
            tipo = x.get("@type")
            if tipo == "JobPosting" or (isinstance(tipo, list) and "JobPosting" in tipo):
                achados.append(x)
            for v in x.values():
                if isinstance(v, (dict, list)):
                    andar(v, fundo + 1)
    for bruto in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html):
        try:
            andar(json.loads(bruto.strip(), strict=False))
        except (ValueError, RecursionError):
            continue
    return achados


def _data(x) -> str:
    m = re.match(r"(20\d\d)-(\d\d)-(\d\d)", str(x or ""))
    try:
        return date(*map(int, m.groups())).isoformat() if m else ""
    except ValueError:
        return ""


def _lugar(x) -> str:
    for li in x if isinstance(x, list) else [x]:
        e = li.get("address") if isinstance(li, dict) else li
        if isinstance(e, dict):
            partes = [curto(e.get(k), 50) for k in ("addressLocality", "addressRegion") if not isinstance(e.get(k), (dict, list))]
            if any(partes):
                return ", ".join(p for p in dict.fromkeys(partes) if p)
        elif isinstance(e, str) and curto(e, 80):
            return curto(e, 80)
    return ""


def _do_json(j: dict, url: str, da_pagina: str) -> Vaga | None:
    titulo = curto(j.get("title"))
    if not titulo or (_data(j.get("validThrough")) or "9999") < date.today().isoformat():      # encerrada
        return None
    bruto = _html.unescape(str(j.get("description") or ""))
    texto = sem_ordens(_html.unescape(internet._strip_html(bruto)))[:MAX_TEXTO] or da_pagina
    org = j.get("hiringOrganization")
    local = _lugar(j.get("jobLocation"))
    mod = "remoto" if "TELECOMMUTE" in str(j.get("jobLocationType")) else modalidade(f"{titulo}\n{texto}")
    extra = " ".join(x for x in (j.get("skills"), j.get("qualifications"), j.get("experienceRequirements")) if isinstance(x, str))
    pede, quer = requisitos(texto + ("\nRequisitos:\n" + extra if extra else ""))
    return Vaga(titulo, url, curto(org.get("name") if isinstance(org, dict) else org, 80), local, mod, niveis(titulo, texto), pede, quer,
                _data(j.get("datePosted")), texto)


_ROTULO = r"(?im)^\W*(?:{})\s*[:\-–]\s*(.{{2,80}})$"
_PARECE = re.compile(r"\b(?:requisitos?|responsabilidades|atividades|candidat\w+|beneficios|contratacao|clt|pj|descricao da vaga|qualificacoes|diferenciais)\b")
_LISTA = re.compile(r"^\W*\d[\d.]* vagas?\b|\bvagas (?:de|para|em|abertas)\b|^vagas\b|\bjobs in\b|\bbuscar vagas\b|\bvagas e empregos\b|\bempregos?\b.*\bvagas\b")


def _pela_regra(html: str, url: str, texto: str) -> Vaga | None:
    def primeiro(rx):
        return next((x for x in (curto(m) for m in re.findall(rx, html)) if x), "")
    titulo = primeiro(r"(?is)<h1[^>]*>(.*?)</h1>") or primeiro(r"(?is)<title[^>]*>(.*?)</title>")
    t = _norm(texto)
    if not titulo or _LISTA.search(_norm(titulo)) or len(set(_PARECE.findall(t))) < 2:
        return None

    def rotulo(nomes):
        m = re.search(_ROTULO.format(nomes), texto)
        return curto(m.group(1), 80) if m else ""
    local = rotulo(r"local(?:iza[cç][aã]o)?|cidade|local de trabalho")
    d = re.search(r"(?i)(?:publicad[ao]|postad[ao]|data)\D{0,20}(\d{1,2})/(\d{1,2})/(20\d\d)", texto)
    pede, quer = requisitos(texto)
    mod = modalidade(f"{titulo}\n{local}\n{texto}")
    return Vaga(titulo, url, rotulo("empresa|contratante|companhia"), "" if re.fullmatch(r"(?i)(?:100% )?remot[oa]|h[ií]brid[oa]|presencial", local) else local,
                mod, niveis(titulo, texto), pede, quer, _data(f"{d[3]}-{int(d[2]):02d}-{int(d[1]):02d}") if d else "", texto)


def extrair(html: str, url: str) -> list[Vaga]:
    texto = _texto(html)
    js = _jsons(html)
    if js:
        saida = []
        for j in js[:20]:
            alvo = j.get("url") if len(js) > 1 and isinstance(j.get("url"), str) else url
            alvo = urllib.parse.urljoin(url, alvo)
            if (v := _do_json(j, alvo if alvo.startswith("http") else url, texto if len(js) == 1 else "")):
                saida.append(v)
        return saida
    v = _pela_regra(html, url, texto)
    return [v] if v else []


_LINK_VAGA = re.compile(r"/(?:vagas?|jobs?|oportunidades?|carreiras?|careers?|issues)/(?:[^/?#]+/)*[^/?#]*[\w-]{4,}", re.I)


def links(html: str, url: str, termos: list[str], limite: int = 5) -> list[str]:
    """Numa pagina de lista: os links de vaga do MESMO site que falam da area dele."""
    dono = urllib.parse.urlsplit(url).hostname
    saida: list[str] = []
    for href, miolo in re.findall(r'(?is)<a\b[^>]*href=["\']([^"\'#]+)[^>]*>(.*?)</a>', html):
        alvo = urllib.parse.urljoin(url, _html.unescape(href.strip()))
        p = urllib.parse.urlsplit(alvo)
        if p.hostname != dono or p.scheme not in ("http", "https") or not _LINK_VAGA.search(p.path) or alvo == url or alvo in saida:
            continue
        dito = _norm(re.sub(r"<[^>]+>|[-_/]", " ", f"{miolo} {p.path}"))
        rotulo = _norm(re.sub(r"<[^>]+>", " ", miolo))
        if any(re.search(rf"\b{re.escape(x)}\b", dito) for x in termos) and not _LISTA.search(rotulo):
            saida.append(alvo)
    return saida[:limite]
