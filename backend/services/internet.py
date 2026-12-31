"""
Internet para a Sexta-Feira: buscar, ler páginas e decidir quando pesquisar.

Antes, a conversa ia direto ao modelo local, que respondia "não tenho acesso
à internet". Agora:

    precisa_internet(pergunta)  ->  a pergunta pede dado atual?
    pesquisar(pergunta)         ->  busca + lê as melhores páginas em paralelo
                                    e monta o contexto numerado [1], [2]...
    recusou_internet(resposta)  ->  o modelo disse que não tem internet?
                                    (aí o chat pesquisa e responde de novo)

Busca: biblioteca `ddgs` (provedores Bing e Yahoo, só links http reais); se
falhar, o HTML leve do DuckDuckGo. Leitura: `trafilatura` extrai o texto
principal da página (sem menu, rodapé, anúncio). Tudo com timeout curto,
cache de 10 min e falha silenciosa: sem internet, a conversa segue como antes.

Privacidade: só a consulta sai da máquina (para o buscador) e o pedido da
página (para o site). Endereços da rede local nunca são abertos.

Tudo que chega de fora passa por services/blindagem antes de sair daqui: uma
página não dá ordens.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field

import httpx

from services import blindagem

log = logging.getLogger("jarvis.internet")

TIMEOUT_S = 6.0
MAX_BYTES = 2_000_000
CACHE_TTL_S = 600
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36")
# Grupos do ddgs tentados em ordem ate juntar resultados. Os provedores
# oscilam (medido em 10/12/2026: "bing" saiu da biblioteca; yahoo sozinho as
# vezes vem vazio; brave sozinho devolve links relativos). Em grupo, ~1,3 s.
PROVEDORES = ("yahoo,brave", "duckduckgo,startpage,mojeek", "yahoo")
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


@dataclass
class Resultado:
    titulo: str
    url: str
    trecho: str = ""
    site: str = ""
    data: str | None = None
    imagem: str | None = None


@dataclass
class Pesquisa:
    consulta: str
    resultados: list[Resultado] = field(default_factory=list)
    contexto: str = ""
    lidas: list[str] = field(default_factory=list)

    def fontes(self) -> list[dict]:
        return [asdict(r) for r in self.resultados]


# ── cache ────────────────────────────────────────────────────────────────────

def _get(chave: str):
    with _lock:
        hit = _cache.get(chave)
        if hit and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]
    return None


def _put(chave: str, valor) -> None:
    with _lock:
        if len(_cache) > 300:
            _cache.pop(next(iter(_cache)))
        _cache[chave] = (time.time(), valor)


# ── quando pesquisar ─────────────────────────────────────────────────────────
_PEDIDO = re.compile(
    r"\b(pesquis\w*|busc\w*|procur\w*|googl\w*|na internet|na web|online|no google|"
    r"d[aá] uma olhada|veja (na|no)|confere)\b", re.I)
_ATUAL = re.compile(
    r"\b(hoje|agora|atual\w*|[uú]ltim[oa]s?|recente\w*|nesta semana|esta semana|essa semana|"
    r"este m[eê]s|este ano|esse ano|ontem|amanh[aã]|ao vivo|em tempo real|202[4-9])\b", re.I)
_TEMA = re.compile(
    r"\b(not[ií]cias?|novidades?|cota[cç][aã]o|pre[cç]o|quanto custa|valor d[oa]|placar|resultado d[oa]|"
    r"quem ganhou|quem venceu|lan[cç]amento|lan[cç]ou|vers[aã]o mais recente|nova vers[aã]o|"
    r"elei[cç]\w*|campeonato|jogo d[oa]|bolsa|bitcoin|d[oó]lar|euro|infla[cç][aã]o|selic|"
    r"previs[aã]o|tr[aâ]nsito|est[aá] aberto|hor[aá]rio de funcionamento|endere[cç]o d[oa])\b", re.I)
_PERGUNTA = re.compile(r"(\?|^\s*(qual|quais|quem|quando|onde|quanto|quantos|como est[aá]|o que aconteceu|"
                       r"tem |existe |me (diga|fala|conta)))", re.I)
# "minha nota", "meus compromissos": dado do Senhor, nao da internet
_LOCAL = re.compile(r"\b(meu pc|meu computador|minha m[aá]quina|no meu|na minha|arquivo|pasta|abr[ae]|"
                    r"toca|tocar|volume|lembre|lembrete|timer|alarme|minhas?|meus?|eu (fiz|tirei|almocei|"
                    r"jantei|fui|estive|deixei|comprei|paguei|anotei|estudei|escrevi)|"
                    r"(?:o )?que eu (?:tenho|preciso|devo|vou)|eu te (?:falei|disse|contei)|sobre mim)\b", re.I)


# Bloco de codigo (a extensao do VSCode manda o trecho selecionado assim):
# o codigo do Senhor nunca vai para o buscador, nem pela pergunta, nem pela
# nova tentativa quando o modelo diz que nao tem internet, nem pela ferramenta.
_CODIGO = re.compile(r"```|~~~")


def tem_codigo(texto: str) -> bool:
    return bool(_CODIGO.search(texto or ""))


def precisa_internet(pergunta: str) -> bool:
    """A pergunta pede informação de fora (atual)? Barato: só expressões."""
    t = (pergunta or "").strip()
    if tem_codigo(t):
        return False
    if len(t) < 6 or len(t) > 600:
        return False
    if re.search(r"[, ](?:acredita|sabia|viu|n[eé])\s*\?$", t, re.I):     # "perdi a hora hoje, acredita?": ele conta
        return False
    if _PEDIDO.search(t) and not _LOCAL.search(t):
        return True
    if _LOCAL.search(t):
        return False
    tema, atual = bool(_TEMA.search(t)), bool(_ATUAL.search(t))
    return (tema and (atual or bool(_PERGUNTA.search(t)))) or (atual and bool(_PERGUNTA.search(t)))


_RECUSA = re.compile(
    r"(n[aã]o tenho acesso (direto |em tempo real )?(à|a) internet|n[aã]o tenho acesso a informa[cç][oõ]es "
    r"(em tempo real|atuais|atualizadas)|n[aã]o posso (acessar|navegar|pesquisar|buscar) (na )?(internet|web)|"
    r"sem acesso (à|a) internet|n[aã]o consigo (acessar|navegar|pesquisar)|"
    r"meu conhecimento (vai|est[aá] limitado|[eé] limitado|se limita)|minhas informa[cç][oõ]es (v[aã]o|s[aã]o) at[eé]|"
    r"data de corte|limitado por minhas configura[cç][oõ]es|informa[cç][oõ]es pr[eé]-programadas)", re.I)


def recusou_internet(resposta: str) -> bool:
    return bool(_RECUSA.search(resposta or ""))


_RUIDO = re.compile(
    r"^\s*(ei |ok |oi )?(?:friday|jarvis)[\s,]*|\b(por favor|pra mim|para mim|na internet|na web|no google|online)\b|"
    r"^\s*(pesquis[ae]|busc[ae]|procur[ae]|pesquisar|buscar|procurar)( sobre| por)?\s+", re.I)


def consulta_de(pergunta: str) -> str:
    q = _RUIDO.sub(" ", pergunta or "")
    q = _RUIDO.sub(" ", q)
    return re.sub(r"\s+", " ", q).strip(" ?.!,") or (pergunta or "").strip()


# ── busca ────────────────────────────────────────────────────────────────────

def _site(url: str) -> str:
    host = urllib.parse.urlparse(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


# links de anuncio e de redirecionamento dos proprios buscadores: nao sao fontes
_ANUNCIO = re.compile(r"^https?://([a-z0-9.-]+\.)?(bing\.com/aclick|duckduckgo\.com/y\.js|google\.[a-z.]+/aclk|"
                      r"googleadservices\.com|doubleclick\.net|r\.search\.yahoo\.com)", re.I)


def _util(url: str) -> bool:
    return url.startswith("http") and not _ANUNCIO.match(url)


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        text = text.replace(a, b)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def _via_ddgs(consulta: str, n: int, noticias: bool) -> list[Resultado]:
    from ddgs import DDGS
    out: list[Resultado] = []
    if noticias:
        try:
            for r in DDGS(timeout=int(TIMEOUT_S)).news(consulta, region="br-pt", max_results=n):
                url = r.get("url") or ""
                if _util(url):
                    out.append(Resultado(r.get("title", "")[:200], url, (r.get("body") or "")[:400], _site(url),
                                         (r.get("date") or "")[:10] or None, r.get("image") or None))
        except Exception as exc:
            log.info("[INTERNET] noticias falharam: %s", exc)
    for prov in PROVEDORES:
        if len(out) >= min(n, 4):
            break
        try:
            res = DDGS(timeout=int(TIMEOUT_S)).text(consulta, region="br-pt", max_results=n, backend=prov)
        except Exception as exc:
            log.info("[INTERNET] %s falhou: %s", prov, exc)
            continue
        for r in res:
            url = r.get("href") or ""
            if _util(url) and all(x.url != url for x in out):
                out.append(Resultado((r.get("title") or "")[:200], url, (r.get("body") or "")[:400], _site(url)))
    return out[:n]


def _via_html(consulta: str, n: int) -> list[Resultado]:
    """Reserva: HTML leve do DuckDuckGo (o mesmo que a Sexta-Feira ja usava)."""
    with httpx.Client(timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}, follow_redirects=True) as c:
        html = c.get("https://html.duckduckgo.com/html/", params={"q": consulta, "kl": "br-pt"}).text
    out: list[Resultado] = []
    for bloco in re.split(r'(?i)<div class="result ', html)[1:]:
        a = re.search(r'(?is)class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', bloco)
        if not a:
            continue
        href = a.group(1)
        m = re.search(r"uddg=([^&]+)", href)
        url = urllib.parse.unquote(m.group(1)) if m else href
        if not _util(url):
            continue
        s = re.search(r'(?is)class="result__snippet"[^>]*>(.*?)</a>', bloco)
        out.append(Resultado(_strip_html(a.group(2))[:200], url, _strip_html(s.group(1))[:400] if s else "",
                             _site(url)))
        if len(out) >= n:
            break
    return out


def buscar(consulta: str, n: int = 6, noticias: bool = False) -> list[Resultado]:
    if tem_codigo(consulta):
        log.info("[INTERNET] consulta com codigo: nao sai do PC")
        return []
    consulta = (consulta or "").strip()[:300]
    if not consulta:
        return []
    chave = f"b|{noticias}|{n}|{consulta.lower()}"
    hit = _get(chave)
    if hit is not None:
        return hit  # type: ignore[return-value]
    res: list[Resultado] = []
    try:
        res = _via_ddgs(consulta, n, noticias)
    except Exception as exc:
        log.info("[INTERNET] ddgs indisponivel: %s", exc)
    if not res:
        try:
            res = _via_html(consulta, n)
        except Exception as exc:
            log.warning("[INTERNET] busca falhou: %s", exc)
    for r in res:
        r.titulo = blindagem.nome_limpo(r.titulo)
        r.trecho = blindagem.limpar(r.trecho, r.site)
    if res:
        _put(chave, res)
    return res


# ── leitura de pagina ────────────────────────────────────────────────────────

def endereco_publico(url: str) -> bool:
    """Nunca abre rede local/loopback (o modelo nao pode usar a busca para
    sondar o roteador ou a propria Sexta-Feira)."""
    try:
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global or ip.is_multicast:       # tambem 100.64/10: o Tailscale
                return False
        return True
    except (OSError, ValueError):
        return False


@dataclass
class Pagina:
    url: str
    titulo: str = ""
    texto: str = ""
    imagem: str | None = None


def _so_publico(pedido: httpx.Request) -> None:
    """Roda antes de CADA pedido, inclusive o de um redirecionamento: conferir
    so no fim deixava um site fazer o PC bater no roteador."""
    if not endereco_publico(str(pedido.url)):
        raise httpx.RequestError("endereco interno", request=pedido)


def ler_pagina(url: str, limite: int = 6000, timeout: float = TIMEOUT_S) -> Pagina | None:
    if not endereco_publico(url):
        return None
    hit = _get(f"p|{url}")
    if hit is not None:
        return hit  # type: ignore[return-value]
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9"},
                          follow_redirects=True, event_hooks={"request": [_so_publico]}) as c:
            with c.stream("GET", url) as r:
                if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
                    return None
                if not endereco_publico(str(r.url)):     # redirecionou para dentro da rede
                    return None
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        break
                html = buf.decode(r.encoding or "utf-8", errors="replace")
    except Exception as exc:
        log.info("[INTERNET] nao li %s: %s", _site(url), type(exc).__name__)
        return None
    aparece, escondido = blindagem.visivel(html)
    texto = ""
    try:
        import trafilatura
        texto = trafilatura.extract(aparece, include_comments=False, include_tables=True, favor_precision=True,
                                    deduplicate=True) or ""
    except Exception as exc:
        log.debug("[INTERNET] trafilatura falhou em %s: %s", _site(url), exc)
    if not texto:
        texto = _strip_html(aparece)
    texto = blindagem.limpar(texto, _site(url))      # antes do corte: metade de uma ordem ainda engana
    if blindagem.MARCA not in texto and blindagem.MARCA in blindagem.limpar(escondido, _site(url)):
        texto = f"{texto[:limite - len(blindagem.MARCA) - 1]}\n{blindagem.MARCA}"
    t = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    img = re.search(r'(?is)<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html) or \
        re.search(r'(?is)<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', html)
    imagem = urllib.parse.urljoin(url, img.group(1)) if img else None
    pag = Pagina(url, blindagem.nome_limpo(_strip_html(t.group(1))) if t else "", texto[:limite],
                 imagem if imagem and imagem.startswith("https://") else None)
    _put(f"p|{url}", pag)
    return pag


# ── pesquisa completa (busca + leitura) ──────────────────────────────────────

def pesquisar(pergunta: str, paginas: int = 3, por_pagina: int = 1800, ao_ler=None) -> Pesquisa:
    """
    Busca e lê as primeiras páginas em paralelo (no máximo ~8 s no total).
    ao_ler(site) é chamado quando cada página começa a ser lida (para a tela).
    """
    consulta = consulta_de(pergunta)
    if tem_codigo(pergunta):
        return Pesquisa(consulta)
    noticias = bool(re.search(r"\bnot[ií]cias?\b|aconteceu|[uú]ltimas", pergunta or "", re.I))
    res = buscar(consulta, n=6, noticias=noticias)
    p = Pesquisa(consulta, res)
    if not res:
        return p
    alvo = res[:paginas]
    lidas: dict[str, Pagina] = {}
    with ThreadPoolExecutor(max_workers=paginas) as ex:
        futs = {}
        for r in alvo:
            if ao_ler:
                try:
                    ao_ler(r.site)
                except Exception:
                    pass
            futs[ex.submit(ler_pagina, r.url, por_pagina)] = r
        feitos, _ = wait(futs, timeout=TIMEOUT_S + 2)
        for f in feitos:
            try:
                pag = f.result()
            except Exception:
                pag = None
            if pag and pag.texto:
                lidas[futs[f].url] = pag
    partes = []
    for i, r in enumerate(res, 1):
        pag = lidas.get(r.url)
        if pag and pag.imagem and not r.imagem:
            r.imagem = pag.imagem
        corpo = (pag.texto if pag else r.trecho).strip()
        if not corpo:
            continue
        data = f", {r.data}" if r.data else ""
        partes.append(f"[{i}] {r.titulo} ({r.site}{data})\n{corpo[:por_pagina if pag else 400]}")
    p.contexto = "\n\n".join(partes)
    p.lidas = [_site(u) for u in lidas]
    return p


def instrucao(p: Pesquisa) -> str:
    """Mensagem de sistema com os resultados, para o modelo responder com base neles."""
    hoje = time.strftime("%d/%m/%Y")
    return (
        f"RESULTADOS DA INTERNET (pesquisados agora, {hoje}, para: \"{p.consulta}\").\n{blindagem.envolver(p.contexto, 'sites')}\n\n"
        "Responda à pergunta do Senhor usando SOMENTE estes resultados para os fatos atuais. "
        "Cite a fonte de cada dado com o número entre colchetes, ex.: [1]. "
        "Se os resultados não trouxerem a resposta, diga isso com franqueza. "
        "Não diga que não tem acesso à internet: o sistema acabou de pesquisar por você."
    )



def fechar(p: Pesquisa, resposta: str, pergunta: str = "") -> str:
    """A resposta conferida contra o que foi lido, com os avisos ao Senhor."""
    fonte = "\n".join([p.contexto, *(f"{r.url} {r.site}" for r in p.resultados)])
    texto, cuidado = blindagem.conferir(resposta, fonte, pergunta)
    sites = [m.group(1) for bloco in re.split(r"\n\n(?=\[\d+\] )", p.contexto) if blindagem.MARCA in bloco
             and (m := re.match(r"\[\d+\] [^\n]*\(([^(),\n]+)", bloco))]
    ignorada = blindagem.aviso(p.contexto, "em " + ", ".join(dict.fromkeys(sites)) if sites else "nos resultados")
    return "\n\n".join(x for x in (texto, cuidado, ignorada) if x)


__all__ = ["Resultado", "Pesquisa", "Pagina", "precisa_internet", "tem_codigo", "recusou_internet", "consulta_de",
           "buscar", "ler_pagina", "pesquisar", "instrucao", "fechar", "endereco_publico"]
