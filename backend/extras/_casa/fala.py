"""Da frase para a ordem, so com regra. A frase INTEIRA tem de ser sobre a casa:
sobrou palavra desconhecida, nao e com este extra."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from services.ferramentas import _norm

MAX_FRASE = 200

APARELHOS = {"luz", "abajur", "luminaria", "lustre", "spot", "led", "plafon", "tv", "ar", "ventilador", "tomada", "cortina",
             "portao", "porta", "fechadura", "umidificador", "aquecedor", "cafeteira", "forno", "fogao", "gas"}
COMODOS = {"sala", "quarto", "cozinha", "banheiro", "escritorio", "varanda", "garagem", "corredor", "quintal", "jardim",
           "suite", "lavanderia", "closet", "sacada", "lavabo", "copa", "terraco"}
_LUGAR = COMODOS | {"entrada", "hall", "area", "servico", "externa", "frente", "fundos", "teto", "jantar", "estar", "casal",
                    "visitas", "cabeceira", "mesa", "espelho", "bancada", "escada", "porao", "piscina", "churrasqueira", "fita", "registro"}
_IGUAL = {"luzes": "luz", "lampada": "luz", "lampadas": "luz", "light": "luz", "lights": "luz", "lamp": "luz", "tvs": "tv",
          "abajures": "abajur", "luminarias": "luminaria", "spots": "spot", "leds": "led", "tomadas": "tomada", "persiana": "cortina",
          "persianas": "cortina", "cortinas": "cortina", "portoes": "portao", "portas": "porta", "fechaduras": "fechadura",
          "ventiladores": "ventilador", "quartos": "quarto"}
_PLURAL = {"luzes", "lampadas", "tvs", "abajures", "luminarias", "spots", "tomadas", "persianas", "cortinas", "portoes", "portas",
           "fechaduras", "ventiladores", "todas", "todos"}
_VAZIAS = {"o", "a", "os", "as", "do", "da", "dos", "das", "de", "no", "na", "nos", "nas", "ao", "um", "uma", "meu", "minha",
           "esse", "essa", "este", "esta", "la", "e", "todas", "todos", "toda", "todo", "casa", "inteira"}
# Nome solto que e do computador, mesmo existindo um aparelho chamado assim no Home Assistant.
_DO_PC = {"spotify", "youtube", "computador", "pc", "notebook", "wifi", "bluetooth", "internet", "musica", "som", "volume", "chrome",
          "navegador", "alarme", "modo", "monitor", "tela", "friday", "jarvis", "microfone", "camera", "voz"}

CORES = {"vermelh": ("vermelho", (255, 0, 0)), "azul": ("azul", (0, 0, 255)), "verde": ("verde", (0, 255, 0)),
         "amarel": ("amarelo", (255, 200, 0)), "laranja": ("laranja", (255, 110, 0)), "rox": ("roxo", (140, 0, 255)),
         "rosa": ("rosa", (255, 60, 160)), "ciano": ("ciano", (0, 255, 255))}
BRANCOS = {"quente": 2700, "neutro": 4000, "frio": 6000}
_COR = (r"(?:(?P<cor>vermelh[oa]|azul|verde|amarel[oa]|laranja|rox[oa]|rosa|ciano)s?|(?:branc[oa]s?|luz)? ?(?P<tom>quentes?|fri[oa]s?|neutr[oa]s?)|"
        r"(?P<branco>branc[oa])s?)")


@dataclass(frozen=True)
class Ordem:
    acao: str
    alvo: frozenset = frozenset()
    todos: bool = False
    valor: object = None
    dito: str = ""


@dataclass
class Pedido:
    ordens: list[Ordem] = field(default_factory=list)
    sobra: str = ""
    agendar: bool = False


def palavras(texto: str) -> frozenset:
    t = re.sub(r"\bar[- ]condicionado\b", "ar", re.sub(r"\b(?:televis(?:ao|or)|smart ?tv)\b", "tv", _norm(texto)))
    return frozenset(_IGUAL.get(w, w) for w in re.findall(r"\w+", t) if w not in _VAZIAS)


class Vocab:
    """As palavras dos aparelhos do Senhor: [(palavras, dominio)]."""

    def __init__(self, itens: list[tuple[frozenset, str]] = ()):
        self.itens = list(itens)
        self.todas = frozenset().union(*(p for p, _ in self.itens)) if self.itens else frozenset()

    def tem(self, ws: frozenset, dominio: str = "") -> bool:
        return any(ws <= p and (not dominio or d == dominio) for p, d in self.itens)

    def alvo(self, texto: str) -> tuple[frozenset, bool] | None:
        ws = palavras(texto)
        if not ws or len(texto) > 60 or ws <= _DO_PC:
            return None
        ok = (ws & APARELHOS and ws <= APARELHOS | _LUGAR | self.todas) or self.tem(ws)
        return (ws, bool(set(re.findall(r"\w+", texto)) & _PLURAL)) if ok else None

    def lugar(self, texto: str) -> frozenset | None:
        ws = palavras(texto)
        return ws if (ws and (ws <= _LUGAR or ws <= self.todas - _DO_PC)) or (not ws and "casa" in texto) else None


# ── Verbos ───────────────────────────────────────────────────────────────────

_LIGA = r"(?:acend(?:e|a|er)|lig(?:a|ue|ar))"
_DESL = r"(?:apag(?:a|ue|ar)|deslig(?:a|ue|ar))"
_POE = (r"(?:deix(?:a|e|ar)|coloc(?:a|ar)|coloque|bot(?:a|e|ar)|poe|ponha|por|ajust(?:a|e|ar)|mud(?:a|e|ar)|regul(?:a|e|ar)|troc(?:a|ar)|troque|"
        rf"pass(?:a|e|ar)|{_LIGA})")
_MAIS = r"(?P<mais>aument(?:a|e|ar)|sobe|suba|subir)"
_MENOS = r"(?P<menos>diminu(?:i|a|ir)|abaix(?:a|e|ar)|baix(?:a|e|ar)|reduz(?:ir|a)?)"
_MUDA = rf"(?:{_MAIS}|{_MENOS})(?: (?:um pouco|um pouquinho|mais|bem|so um pouco))?"
_PARA = r"(?:em|para|pra|a|ate|no|com)"
_D = r"d[aeo]s?"
_PCT = r"(?P<n>\d{1,3}) ?(?:%|por cento)"
_GRAU = r"(?:graus?(?: celsius)?|°c?|oc?)"

_R = lambda p: re.compile(p)                     # noqa: E731
_VOLUME = (_R(rf"{_MUDA} (?:o )?(?:volume|som) (?:{_D}|n[ao]s?) (?P<x>.+?)(?: {_PARA} (?P<n>\d{{1,3}})(?: ?%| por cento)?)?"),
           _R(rf"(?:{_POE} )?(?:o )?(?:volume|som) {_D} (?P<x>.+?) {_PARA} (?P<n>\d{{1,3}})(?: ?%| por cento)?"),
           _R(rf"{_POE} (?P<x>.+?) (?:no|em|com|com o) volume (?:em )?(?P<n>\d{{1,3}})(?: ?%| por cento)?"),
           _R(rf"{_MUDA} (?P<x>a tv.*)"))
_MUDO = _R(r"(?:(?:muta|mute|mutar|silencia|silenciar) (?P<x>.+)|(?:tira|corta|desliga) o som d[ao] (?P<y>.+)|(?:deixa|coloca|bota|poe) (?P<z>.+?) (?:n[oa] )?(?:muda|mudo|sem som))")
_SOM = _R(r"(?:desmuta|desmutar) (?P<x>.+)|(?:volta|liga|devolve) o som d[ao] (?P<y>.+)|tira (?P<z>.+?) do mudo")
_TEMP = (_R(rf"(?:{_POE} )?(?:a temperatura {_D} )?(?P<x>.+?) {_PARA} (?P<n>\d{{1,2}}(?:[.,]\d)?)(?: ?{_GRAU})?"),
         _R(rf"{_POE} (?P<n>\d{{1,2}}(?:[.,]\d)?) ?{_GRAU} n[ao] (?P<x>.+)"),
         _R(rf"{_MUDA} a temperatura {_D} (?P<x>.+?)(?: {_PARA} (?P<n>\d{{1,2}}(?:[.,]\d)?)(?: ?{_GRAU})?)?"),
         _R(rf"{_POE} (?P<x>.+?) mais (?:(?P<menos>fri[oa]|gelad[oa]|fresc[oa])|(?P<mais>quente))"))
_BRILHO = (_R(rf"(?:{_POE} )?(?:o brilho {_D} )?(?P<x>.+?) (?:{_PARA} )?{_PCT}(?: de brilho)?"),
           _R(rf"(?:{_POE} )?(?:o )?brilho {_D} (?P<x>.+?) {_PARA} (?P<n>\d{{1,3}})"),
           _R(rf"{_MUDA} (?:(?:o brilho|a intensidade) {_D} )?(?P<x>.+?)(?: {_PARA} {_PCT})?"),
           _R(rf"{_POE} (?P<x>.+?) mais (?:(?P<mais>fortes?|clar[oa]s?)|(?P<menos>frac[oa]s?|escur[oa]s?))"),
           _R(rf"{_POE} (?:o brilho {_D} )?(?P<x>.+?) (?:(?P<max>no maximo)|(?P<min>no minimo)|(?P<meio>pela metade|na metade|a meia luz))"))
_CORES = _R(rf"(?P<v>{_POE} )?(?P<c>a cor {_D} )?(?P<x>.+?) (?:(?:para|pra|em|de|na cor|com a cor|com luz) )?{_COR}")
_CENA = _R(r"(?P<v>ativ(?:a|e|ar)|acion(?:a|e|ar)|lig(?:a|ue|ar)|coloc(?:a|ar)|roda|rodar|chama|poe|bota) (?:a |o |no )?(?P<k>cena|modo) (?:d[aeo] )?(?P<x>.+)")
_ABRE = _R(r"(?:(?P<abrir>abr(?:e|a|ir)|sob(?:e|a)|subir|levant(?:a|e|ar))|(?P<fechar>fech(?:a|e|ar)|desc(?:e|a|er)|baix(?:a|e|ar)|abaix(?:a|e|ar)))"
           r" (?P<x>.+)")
_TRANCA = _R(r"(?P<des>des)?tran(?:c(?:a|ar)|que) (?P<x>.+)")
_ALARME = _R(r"(?:(?P<l>ativ(?:a|e|ar)|lig(?:a|ue|ar))|(?P<d>desativ(?:a|e|ar)|deslig(?:a|ue|ar))|(?P<a>arm(?:a|e|ar))|(?P<b>desarm(?:a|e|ar))) o alarme"
             r"(?P<c> (?:da casa|de seguranca|residencial))?")
_TUDO = _R(rf"(?:(?P<so>apag(?:a|ue|ar))|deslig(?:a|ue|ar)) tudo(?: (?:d[ao]|n[ao]|em) (?P<x>.+))?")
_ONOFF = _R(rf"(?:(?P<l>{_LIGA})|(?P<d>{_DESL})) (?P<x>.+)")

# ── Perguntas ────────────────────────────────────────────────────────────────

_ACESA = r"(?:aces[ao]s?|ligad[ao]s?)"
_ESTA = r"(?:esta|estao|ta|tao|ficou|ficaram|continua|continuam)"
_ACESAS = _R(rf"(?:quais|que|quantas) (?:sao )?(?:as )?(?:luz|luzes|lampadas?)(?: (?:d[ao]|n[ao]) (?P<x>.+?))? {_ESTA} {_ACESA}(?: (?:em|n[ao]) (?P<y>.+))?|"
             rf"(?:tem|ficou|deixei|esqueci|ha) (?:alguma )?(?:luz|lampada) {_ACESA}(?: (?:em|n[ao]) (?P<z>.+))?")
_LIGADOS = _R(rf"(?:o que|que aparelhos?|quais aparelhos)(?: e que)? {_ESTA} {_ACESA}(?: (?:em|n[ao]) (?P<x>.+))?")
_ESTADO = _R(rf"(?:(?:sera que|me diz se|ve se|veja se|confere se|sabe se) )?(?P<x>.+?) (?:ja )?{_ESTA} (?:aces|ligad|apagad|desligad|abert|fechad|trancad|destrancad)[ao]s?")
_GRAUS = _R(r"(?:(?:me diz|me fala|sabe) )?(?:quantos graus|(?:qual|quanto)(?: e| esta| ta)? a temperatura|que temperatura|como (?:esta|ta) a temperatura)"
            r"(?: (?:esta|ta|faz|tem|e|fazendo|agora|ai))* (?:n[ao]|d[ao]|em) (?P<x>.+)")
_LISTAR = _R(r"(?:quais|que|list(?:a|e|ar)|mostr(?:a|e|ar))(?: sao)?(?: me)?(?: os)? (?:aparelhos|dispositivos)(?: (?:da|de|na|em) (?:minha )?casa| inteligentes)+"
             r"(?: (?:voce|vc) (?:controla|conhece|ve|achou))?|(?:quais|que) (?:aparelhos|dispositivos) (?:voce|vc) controla(?: (?:em|na) casa)?|"
             r"(?:atualiza|procura|descobre)(?: de novo)? os (?:aparelhos|dispositivos) da casa")

_INICIO = _R(r"(?:(?:ei|ok|oi|hey) )?(?:(?:friday|jarvis)\b[ ,.:!]*)?(?:por (?:favor|gentileza)[, ]*)?"
             r"(?:(?:(?:voce|vc|tu) )?(?:pode|poderia|consegue|da pra|da para) |(?:quero|preciso) que (?:voce|vc) )?")
_FIM = _R(r"(?:,? (?:por (?:favor|gentileza)|friday|jarvis|senhora|agora|ja|ai|(?:pra|para) mim|(?:ta )?ok|obrigado))+$")
_HORA = r"(?:as|a partir das?|la pelas) \d{1,2}(?:[:h]\d{0,2})?(?: horas?)?(?: (?:da|de) (?:manha|tarde|noite))?"
_UNICA = _R(rf",? (?:(?:hoje|amanha)(?: (?:a noite|de manha|a tarde))?(?: {_HORA})?|{_HORA}(?: (?:de )?(?:hoje|amanha))?|mais tarde|"
            r"(?:em|daqui a|daqui) (?:\d+|um|uma|dois|duas|cinco|meia|dez|quinze|vinte|trinta) (?:segundos?|minutos?|min|horas?)|depois de \d+ (?:minutos?|horas?))$")
_NUM = {"dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
        "dezoito": 18, "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60, "setenta": 70,
        "oitenta": 80, "noventa": 90, "cem": 100}
_UNID = {"um": 1, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9}
_RE_NUM = _R(rf"\b({'|'.join(_NUM)})(?: e ({'|'.join(_UNID)}))?\b")
_SEPARA = _R(r"\s*[,;]\s*(?:(?:e|depois|tambem|entao)\s+)?|\s+e\s+(?:(?:depois|tamb[eé]m|a[ií])\s+)?|\s+depois\s+")
_NAO_DIVIDE = _R(r"(?:me )?(?:lembr|avis|anot|adicion|escrev|mand|envi|cri[ae]|diz|fal[ae]|marc|agend|quando|se |sempre|tod[oa]s? |nao )")


def _g(m: re.Match, *nomes: str) -> str:
    return next((m.group(n) for n in nomes if n in m.re.groupindex and m.group(n)), "")


def _num(m: re.Match) -> float | None:
    n = _g(m, "n")
    return float(n.replace(",", ".")) if n else None


def _uma(t: str, v: Vocab) -> Ordem | None:
    """Um trecho -> uma ordem. A ordem das tentativas vai do mais especifico ao mais solto."""
    def pronta(acao, x, valor=None, precisa: frozenset | set = frozenset(), dominio=""):
        a = v.alvo(x)
        if not a or ((precisa or dominio) and not (a[0] & set(precisa) or (dominio and v.tem(a[0], dominio)))):
            return None
        return Ordem(acao, a[0], a[1], valor, t)

    for r in _VOLUME:
        if (m := r.fullmatch(t)):
            n = _num(m)
            o = pronta("volume" if n is not None else "volume_delta", m["x"], n if n is not None else 10 if _g(m, "mais") else -10,
                       {"tv"}, "media_player")
            if o:
                return o
    for r, mudo in ((_MUDO, True), (_SOM, False)):
        if (m := r.fullmatch(t)) and (o := pronta("mudo", _g(m, "x", "y", "z"), mudo, {"tv"}, "media_player")):
            return o
    if (m := _CENA.fullmatch(t)):
        ws, livre = palavras(m["x"]), m["k"] == "cena" and re.match(r"ati|aci|lig", m["v"])
        if ws and (livre or v.tem(ws, "scene") or v.tem(ws | {"modo"}, "scene")):
            return Ordem("cena", ws, False, None, t)
    if (m := _ALARME.fullmatch(t)) and (m["c"] or m["a"] or m["b"]):   # "desliga o alarme" solto e o despertador
        return Ordem("armar" if m["l"] or m["a"] else "desarmar", frozenset({"alarme"}), False, None, t)
    if (m := _TRANCA.fullmatch(t)) and (o := pronta("destrancar" if m["des"] else "trancar", m["x"], None, {"porta", "fechadura", "portao"}, "lock")):
        return o
    if (m := _TUDO.fullmatch(t)):
        lugar = v.lugar(m["x"]) if m["x"] else frozenset()
        if lugar is not None and (v.itens or lugar):
            return Ordem("apagar_tudo" if m["so"] else "desligar_tudo", lugar, True, None, t)
    if (m := _ABRE.fullmatch(t)):
        o = pronta("abrir" if m["abrir"] else "fechar", m["x"], None, {"portao", "porta", "cortina", "gas"}, "cover")
        if not o and re.match(r"abr|fech", t) and palavras(m["x"]) == {"garagem"}:
            o = Ordem("abrir" if m["abrir"] else "fechar", frozenset({"garagem"}), False, None, t)
        if o:
            return o
    for r in _TEMP:
        if (m := r.fullmatch(t)):
            n = _num(m)
            o = pronta("temp" if n is not None else "temp_delta", m["x"], n if n is not None else 1 if _g(m, "mais") else -1, {"ar"}, "climate")
            if o and not re.search(r"\bbrilho\b|%|por cento", t):
                return o
    if (m := _ONOFF.fullmatch(t)) and re.match(r"acend|apag", t) and (ws := palavras(m["x"])) <= _LUGAR and ws & COMODOS:
        return Ordem("ligar" if m["l"] else "desligar", ws | {"luz"}, True, None, t)       # "apaga a sala": so as luzes de la
    if (m := _ONOFF.fullmatch(t)) and v.tem(palavras(m["x"])) and (o := pronta("ligar" if m["l"] else "desligar", m["x"])):
        return o
    for r in _BRILHO:
        if (m := r.fullmatch(t)):
            n = 100 if _g(m, "max") else 5 if _g(m, "min") else 50 if _g(m, "meio") else _num(m)
            if n is None and not (_g(m, "mais") or _g(m, "menos")):
                continue
            o = pronta("brilho" if n is not None else "brilho_delta", m["x"], n if n is not None else 20 if _g(m, "mais") else -20,
                       {"luz", "abajur", "luminaria", "lustre", "spot", "led", "plafon"}, "light")
            if o:
                return o
            if n is not None and (o := pronta("volume", m["x"], n, {"tv"})):     # "deixa a TV em 20%"
                return o
    if (m := _CORES.fullmatch(t)) and (o := pronta("cor", m["x"], None, {"luz", "abajur", "luminaria", "lustre", "spot", "led", "plafon"}, "light")):
        if m["v"] or m["c"] or len(o.alvo) > 1:
            if m["cor"]:
                cor = next(k for k in CORES if m["cor"].startswith(k))
            else:
                cor = {"q": "quente", "f": "frio", "n": "neutro"}[(m["tom"] or "n")[0]]
            return replace(o, valor=cor)
    if (m := _ONOFF.fullmatch(t)):
        o = pronta("ligar" if m["l"] else "desligar", m["x"])
        if o and not (o.alvo <= {"porta", "portao", "fechadura"} | _LUGAR):
            return o
    return None


def _pergunta(t: str, v: Vocab) -> Ordem | None:
    if (m := _ACESAS.fullmatch(t)):
        onde = _g(m, "x", "y", "z")
        lugar = v.lugar(onde) if onde else frozenset()
        return Ordem("acesas", lugar, True, None, t) if lugar is not None else None
    if _LISTAR.fullmatch(t):
        return Ordem("listar", dito=t)
    if (m := _LIGADOS.fullmatch(t)) and (v.itens or m["x"]):
        lugar = v.lugar(m["x"]) if m["x"] else frozenset()
        return Ordem("ligados", lugar, True, None, t) if lugar is not None else None
    if (m := _GRAUS.fullmatch(t)):
        lugar = v.lugar(m["x"])
        return Ordem("graus", lugar, False, None, t) if lugar is not None else None
    if (m := _ESTADO.fullmatch(t)) and (a := v.alvo(m["x"])):
        return Ordem("estado", a[0], a[1], None, t)
    return None


def _limpa(frase: str) -> str:
    t = _norm(frase).strip(" .!?…")
    t = _FIM.sub("", _INICIO.sub("", t, count=1)).strip(" .!?,")
    t = re.sub(r"\bar[- ]condicionado\b", "ar", re.sub(r"\b(?:televis(?:ao|or)|smart ?tv)\b", "tv", t))
    return _RE_NUM.sub(lambda m: str(_NUM[m[1]] + (_UNID[m[2]] if m[2] and _NUM[m[1]] >= 20 else 0)), t)


def entender(frase: str, v: Vocab) -> Pedido | None:
    if len(frase) > MAX_FRASE or "\n" in frase.strip():
        return None
    t = _limpa(frase)
    if (o := _pergunta(t, v)):
        return Pedido([o])
    if (m := _UNICA.search(t)) and _varias(t[:m.start()], "", v):
        return Pedido(agendar=True)
    return _varias(t, frase, v)


def _varias(t: str, frase: str, v: Vocab) -> Pedido | None:
    if (o := _uma(t, v)):
        return Pedido([o])
    partes = [p for p in _SEPARA.split(t) if p]
    if len(partes) < 2 or _NAO_DIVIDE.match(t):
        return None
    originais = [p for p in _SEPARA.split(frase.strip()) if p]
    ordens: list[Ordem] = []
    sobra: list[str] = []
    for i, p in enumerate(partes):
        p = _FIM.sub("", p)
        o = _uma(p, v)
        if not o and ordens and not sobra:       # "apaga a luz da sala e do quarto", "liga a luz e o ar"
            antes = ordens[-1]
            verbo = antes.dito.split()[0]
            tipo = next(iter(antes.alvo & APARELHOS), "")
            o = _uma(f"{verbo} {p}", v) if re.match(r"(?:o|a|os|as) ", p) else _uma(f"{verbo} {tipo} {p}", v) if re.match(r"d[ao]s? ", p) else None
        if o and sobra and re.match(r"\w+r ", p):
            return None                          # "vou ali e apagar a luz": infinitivo nao e ordem
        if o:
            ordens.append(o)
        else:
            sobra.append(originais[i] if len(originais) == len(partes) else p)
    return Pedido(ordens, " e ".join(s.strip(" .!?") for s in sobra)) if ordens else None
