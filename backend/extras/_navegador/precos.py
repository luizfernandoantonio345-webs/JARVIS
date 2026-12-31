"""Achar o preco numa pagina, por regra, e comparar lojas.

So vale numero escrito na pagina: nos dados do produto (JSON-LD, meta) ou no texto.
Nada passa pelo modelo e o preco do resumo do buscador nao conta. Valores em centavos.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime

from extras._navegador import rede
from services import internet
from services.ferramentas import _norm

MAX_LOJAS = 5
TEMPO_COMPARAR_S = 22

_NUM = r"(?:\d{1,3}(?:\.\d{3})+|\d{1,7})(?: ?,\d{2}(?!\d|\s?x\b))?"
# "299.90" e "299 90" (centavos soltos): na duvida, nenhum preco e melhor que o errado
_NUM += r"(?!\d|\.\d| \d{2}(?!\d|\s?x\b|\s?%))"
_REAL = re.compile(rf"R\$\s*({_NUM})", re.I)
_PARCELA = re.compile(rf"(\d{{1,2}})\s*x\s*(?:sem juros\s*)?(?:de\s*)?R\$\s*({_NUM})(\s*(?:sem juros|s/ ?juros))?", re.I)
_A_VISTA = re.compile(r"[aà] vista|\bpix\b|\bboleto\b|d[eé]bito", re.I)
# numeros com R$ que nao sao o preco do produto
_OUTRO_ANTES = re.compile(r"(?:economi[zs]\w*|desconto(?: de)?|frete\w*|entrega|cupom|cashback|acima de|a partir de|ganhe|pontos|"
                          r"compras? (?:de|acima)|era|antes|\bde:?|garantia\w*|seguro)\s*:?\s*$", re.I)
_OUTRO_DEPOIS = re.compile(r"^\s*(?:de (?:desconto|economia|cashback|frete)|off\b|/m[eê]s|por m[eê]s)", re.I)


@dataclass
class Preco:
    centavos: int
    a_vista: bool = False
    parcelas: int = 0
    parcela: int = 0

    def texto(self) -> str:
        t = reais(self.centavos) + (" à vista" if self.a_vista else "")
        return t + (f" (ou {self.parcelas}x de {reais(self.parcela)})" if self.parcelas > 1 else "")


def reais(centavos: int) -> str:
    return "R$ " + f"{centavos / 100:,.2f}".translate(str.maketrans(",.", ".,"))


def centavos_de(texto: object) -> int | None:
    """"1.234,56" e "1234.56" -> 123456. Nos dados da pagina aparecem os dois jeitos."""
    t = re.sub(r"[^\d.,]", "", str(texto if texto is not None else ""))
    if not re.search(r"\d", t):
        return None
    if re.search(r",\d{1,2}$", t):
        t = t.replace(".", "").replace(",", ".")
    elif re.search(r"^\d{1,3}(?:\.\d{3})+$", t):
        t = t.replace(".", "")
    else:
        t = t.replace(",", "")
    try:
        v = round(float(t) * 100)
    except ValueError:
        return None
    return v if 0 < v < 10**10 else None


def valor_dito(texto: str) -> int | None:
    """"300", "R$ 1.299,90", "1500 reais", "2,5 mil"."""
    m = re.search(r"(\d[\d.,]*)( mil\b)?", texto or "", re.I)
    if not m:
        return None
    v = centavos_de(m.group(1).rstrip(".,"))
    return v * 1000 if v and m.group(2) else v


# ── Dados do produto escritos pela loja ──────────────────────────────────────

def _produtos(html: str) -> list[dict]:
    achados: list[dict] = []

    def andar(x, fundo=0):
        if fundo > 8:
            return
        if isinstance(x, list):
            for i in x[:200]:
                andar(i, fundo + 1)
        elif isinstance(x, dict):
            tipo = x.get("@type")
            if "Product" in (tipo if isinstance(tipo, list) else [tipo]) and x.get("offers"):
                achados.append(x)
                return
            for v in x.values():
                if isinstance(v, (dict, list)):
                    andar(v, fundo + 1)
    for bloco in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html)[:20]:
        try:
            andar(json.loads(bloco.strip(), strict=False))
        except (ValueError, RecursionError):
            continue
    return achados


def _da_oferta(ofertas: object) -> int | None:
    precos = []
    for o in (ofertas if isinstance(ofertas, list) else [ofertas]):
        if not isinstance(o, dict) or str(o.get("priceCurrency") or "BRL").upper() != "BRL":
            continue
        if re.search(r"OutOfStock|SoldOut|Discontinued", str(o.get("availability") or "")):
            continue
        espec = o.get("priceSpecification")
        espec = espec[0] if isinstance(espec, list) and espec else espec
        v = o.get("lowPrice") or o.get("price") or (espec.get("price") if isinstance(espec, dict) else None)
        if (c := centavos_de(v)):
            precos.append(c)
    return min(precos) if precos else None


_META = re.compile(r'(?is)<(?:meta|span|div|data|p)\b[^>]*(?:property|name|itemprop)=["\'](?:product:price:amount|og:price:amount|price)["\'][^>]*>')


def _da_meta(html: str) -> int | None:
    moeda = re.search(r'(?is)<meta[^>]*(?:price:currency|priceCurrency)["\'][^>]*content=["\'](\w+)', html)
    if moeda and moeda.group(1).upper() != "BRL":
        return None
    for tag in _META.finditer(html):
        if (m := re.search(r'content=["\']([^"\']+)', tag.group(0), re.I)) and (v := centavos_de(m.group(1))):
            return v
    return None


# ── Preco no texto ───────────────────────────────────────────────────────────

@dataclass
class _Visto:
    centavos: int
    a_vista: bool
    onde: int


def _no_texto(texto: str) -> tuple[list[_Visto], list[tuple[int, int, int]]]:
    """(precos, parcelamentos). "de R$ 400 por R$ 300" so conta o 300."""
    parcelas = [(int(m[1]), centavos_de(m[2]) or 0, m.start()) for m in _PARCELA.finditer(texto)]
    dentro = [(m.start(), m.end()) for m in _PARCELA.finditer(texto)]
    vistos = []
    for m in _REAL.finditer(texto):
        if any(a <= m.start() < b for a, b in dentro):
            continue
        antes, depois = texto[max(0, m.start() - 30):m.start()], texto[m.end():m.end() + 30]
        if _OUTRO_ANTES.search(antes) or _OUTRO_DEPOIS.search(depois):
            continue
        v = centavos_de(m.group(1))
        if v and v >= 100:
            junto = re.split(r"R\$|\d{1,2}\s*x\b", depois, flags=re.I)[0]
            vistos.append(_Visto(v, bool(_A_VISTA.search(junto) or re.search(r"(?:[aà] vista|pix|boleto)\W*(?:por\W*)?$", antes, re.I)), m.start()))
    return vistos, parcelas


def _termos(produto: str) -> list[str]:
    parados = {"de", "do", "da", "dos", "das", "com", "para", "pra", "um", "uma", "o", "a", "e", "no", "na", "em", "loja", "lojas"}
    t = re.sub(r"(\d) (tb|gb|mb|mhz|hz|w|kg|g|l|ml|mm|cm|pol)\b", r"\1\2", _norm(produto))
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in parados]


def combina(produto: str, nome: str) -> bool:
    """O nome na pagina e do que foi pedido? Numero (1tb, 15) tem de bater;
    das palavras, a maioria."""
    termos = _termos(produto)
    alvo = set(_termos(nome))
    if not termos:
        return False
    if any(re.search(r"\d", w) and w not in alvo for w in termos):
        return False
    letras = [w for w in termos if not re.search(r"\d", w)]
    return sum(w in alvo or w.rstrip("s") in alvo for w in letras) * 3 >= len(letras) * 2


def _e_do_produto(produto: str, antes: str) -> bool:
    """Na vitrine, o preco e do nome mais proximo acima dele, ate o preco anterior."""
    termos = set(_termos(produto))
    for li in reversed(_REAL.split(antes)[-1].split("\n")):
        if combina(produto, li):
            return True
        if termos & set(_termos(li)):
            return False                         # outro produto da mesma familia
    return False


def preco_de(pag: rede.Pagina, produto: str = "") -> Preco | None:
    """O preco principal da pagina; None se nao der para ter certeza de qual e."""
    vistos, parcelas = _no_texto(pag.texto)
    produtos = _produtos(pag.html)
    if produto and len(produtos) > 1:
        produtos = [p for p in produtos if combina(produto, str(p.get("name") or ""))][:1]
    if produto and not (combina(produto, pag.titulo) or any(combina(produto, str(p.get("name") or "")) for p in produtos)):
        return None
    centavos = _da_oferta(produtos[0].get("offers")) if len(produtos) == 1 else None
    centavos = centavos or (_da_meta(pag.html) if len(produtos) <= 1 else None)
    if centavos:
        a_vista = any(v.centavos == centavos and v.a_vista for v in vistos)
    elif not vistos:
        return None
    else:
        distintos = {v.centavos for v in vistos}
        if len(distintos) > 4:                   # vitrine: qual deles seria o preco?
            if not produto:
                return None
            perto = [v for v in vistos if _e_do_produto(produto, pag.texto[max(0, v.onde - 300):v.onde])]
            if not perto:
                return None
            v = perto[0]
        else:
            v = next((x for x in vistos if x.a_vista), vistos[0])
        centavos, a_vista = v.centavos, v.a_vista
    # o parcelamento so e deste preco se o total ficar perto dele
    n, cada = next(((n, c) for n, c, _ in parcelas if n > 1 and centavos * 0.97 <= n * c <= centavos * 1.6), (0, 0))
    return Preco(centavos, a_vista, n, cada)


# ── Comparar lojas ───────────────────────────────────────────────────────────

_USADO = re.compile(r"\b(?:usad[oa]|recondicionad[oa]|seminov[oa]|vitrine|open box)\b")


def comparar(produto: str) -> tuple[str, str]:
    """(card, fala). Pesquisa, le as lojas e mostra o que estava nas paginas."""
    achados = internet.buscar(f"{produto} preço comprar", n=10)
    if not achados:
        return ("Não consegui pesquisar agora, senhor: sem internet ou o buscador não respondeu.",) * 2
    lojas: dict[str, internet.Resultado] = {}
    for r in achados:
        lojas.setdefault(r.site, r)
    prontos: list[tuple[int, str, Preco, str, bool]] = []
    fechados: list[str] = []
    ex = ThreadPoolExecutor(max_workers=6, thread_name_prefix="precos")
    futuros = {ex.submit(rede.ler, r.url): r for r in list(lojas.values())[:8]}
    feitos, _ = wait(futuros, timeout=TEMPO_COMPARAR_S)
    ex.shutdown(wait=False, cancel_futures=True)
    for f in feitos:
        r = futuros[f]
        try:
            pag = f.result()
        except rede.Falha as e:
            if e.definitiva:
                fechados.append(r.site)
            continue
        if (p := preco_de(pag, produto)):
            prontos.append((p.centavos, r.site, p, pag.url, bool(_USADO.search(_norm(pag.titulo)))))
    hora = f"{datetime.now():%d/%m às %H:%M}"
    nao_deixam = f"\nNão me deixaram ler: {', '.join(sorted(fechados)[:5])}." if fechados else ""
    if not prontos:
        txt = f"Pesquisei “{produto}”, mas nenhuma página que consegui ler mostrava o preço desse produto, senhor."
        return txt + nao_deixam + f"\nConsulta de {hora}.", txt
    prontos.sort(key=lambda x: x[0])
    linhas = [f"- **{site}**: {p.texto()}{' (usado ou recondicionado)' if usado else ''}\n  {url}"
              for _, site, p, url, usado in prontos[:MAX_LOJAS]]
    card = (f"Preços de “{produto}”, do menor para o maior:\n" + "\n".join(linhas) + nao_deixam +
            f"\nConsultado em {hora}. O preço pode mudar e o frete não está incluído. Não comprei nada.")
    _, site, p, _, usado = prontos[0]
    n = len(prontos[:MAX_LOJAS])
    fala = (f"Só achei o preço em uma loja: {reais(p.centavos)} na {site}." if n == 1 else
            f"O menor preço que achei foi {reais(p.centavos)}{', usado,' if usado else ''} na {site}, entre {n} lojas.")
    return card, fala
