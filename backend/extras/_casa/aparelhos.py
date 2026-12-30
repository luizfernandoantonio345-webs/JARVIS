"""Os aparelhos: achar o que o Senhor quis dizer, mandar, conferir o estado e saber voltar."""
from __future__ import annotations

import colorsys
import re
import time
from dataclasses import dataclass, field

from . import ha
from .fala import BRANCOS, CORES, Ordem, Vocab, palavras

INTERVALO = 0.3
PRAZO = {"light": 4, "switch": 4, "input_boolean": 3, "fan": 5}
PRAZO_LONGO = 10                                 # TV, ar, portao

LIGAVEIS = {"light", "switch", "input_boolean", "media_player", "climate", "fan", "humidifier"}
_DOMINIOS = {
    "ligar": LIGAVEIS, "desligar": LIGAVEIS, "brilho": {"light"}, "brilho_delta": {"light"}, "cor": {"light"},
    "temp": {"climate"}, "temp_delta": {"climate"}, "volume": {"media_player"}, "volume_delta": {"media_player"}, "mudo": {"media_player"},
    "cena": {"scene"}, "abrir": {"cover", "valve", "lock"}, "fechar": {"cover", "valve", "lock"}, "trancar": {"lock", "cover"},
    "destrancar": {"lock"}, "armar": {"alarm_control_panel"}, "desarmar": {"alarm_control_panel"},
    "estado": LIGAVEIS | {"cover", "valve", "lock", "alarm_control_panel"},
}
CONTROLA = set().union(*_DOMINIOS.values())
_TIPO = {"light": "luz", "climate": "ar", "fan": "ventilador", "scene": "cena", "alarm_control_panel": "alarme", "humidifier": "umidificador",
         "switch": "tomada", "input_boolean": "tomada", "valve": "registro"}
_PERIGO = {"portao", "porta", "fechadura", "tranca", "alarme", "gas", "forno", "fogao", "cooktop", "caldeira", "aquecedor", "cerca", "cofre"}


@dataclass
class Aparelho:
    id: str
    nome: str
    comodo: str
    estado: str
    attrs: dict = field(default_factory=dict)

    @property
    def dominio(self) -> str:
        return self.id.split(".", 1)[0]

    @property
    def no_nome(self) -> frozenset:
        return palavras(self.nome)

    @property
    def tipos(self) -> set[str]:
        d, classe, n = self.dominio, str(self.attrs.get("device_class") or ""), self.no_nome
        if d == "media_player":
            return {"tv"} if classe == "tv" or "tv" in n else set()
        if d == "lock":
            return {"fechadura", "porta"}
        if d == "cover":
            return {"portao"} if classe in ("garage", "gate") or "portao" in n else {"porta"} if classe == "door" or "porta" in n else {"cortina"}
        if d == "switch" and "luz" in n:
            return {"luz"}
        return {_TIPO[d]} if d in _TIPO else set()

    @property
    def palavras(self) -> frozenset:
        return self.no_nome | palavras(self.comodo) | self.tipos

    @property
    def luz(self) -> bool:
        return self.dominio == "light" or (self.dominio == "switch" and "luz" in self.no_nome)

    @property
    def fora(self) -> bool:
        return self.estado == "unavailable" or (self.estado == "unknown" and self.dominio != "scene")

    @property
    def ligado(self) -> bool:
        return self.estado not in ("off", "standby", "unavailable", "unknown")


def _limpo(x: object) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>`]", " ", str(x or ""))).strip()[:60]


def ler() -> list[Aparelho]:
    crus, onde = ha.estados(), ha.comodos()
    todos = []
    for c in crus:
        a = c.get("attributes") if isinstance(c.get("attributes"), dict) else {}
        todos.append(Aparelho(c["entity_id"], _limpo(a.get("friendly_name")) or _limpo(c["entity_id"].split(".", 1)[1].replace("_", " ")),
                              _limpo(onde.get(c["entity_id"])), str(c.get("state") or "unknown"), a))
    ha.guardar_nomes(sorted([d.id, d.nome, d.comodo] for d in todos if d.dominio in CONTROLA or d.attrs.get("device_class") == "temperature"))
    return todos


_vocab: tuple[list, Vocab] | None = None


def vocab() -> Vocab:
    """As palavras dos aparelhos ja vistos, sem rede."""
    global _vocab
    n = ha.nomes()
    if _vocab is None or _vocab[0] is not n:
        ds = [Aparelho(i, nome, comodo, "") for i, nome, comodo in n]
        _vocab = (n, Vocab([(d.palavras, d.dominio) for d in ds if d.dominio in CONTROLA]
                           + [(palavras(d.comodo), "sensor") for d in ds if d.comodo]))
    return _vocab[1]


def sensivel(d: Aparelho, todos: list[Aparelho] = (), fundo: int = 0) -> bool:
    """Fechadura, portao, alarme, gas e forno. Grupo e cena valem pelo que tem dentro."""
    if d.dominio in ("lock", "alarm_control_panel", "valve", "siren"):
        return True
    if d.dominio == "cover" and not d.tipos & {"cortina"}:
        return True
    if d.dominio not in ("light", "scene") and d.no_nome & _PERIGO and "luz" not in d.no_nome:
        return True
    dentro = d.attrs.get("entity_id")
    if isinstance(dentro, (list, tuple)) and fundo < 3:
        por_id = {x.id: x for x in todos}
        return any(sensivel(por_id.get(str(i)) or Aparelho(str(i), str(i).split(".")[-1].replace("_", " "), "", ""), todos, fundo + 1)
                   for i in dentro if str(i) != d.id)
    return False


# ── Qual? ────────────────────────────────────────────────────────────────────

def achar(o: Ordem, todos: list[Aparelho]) -> tuple[list[Aparelho], list[Aparelho]]:
    """(os certos, opcoes para perguntar). Os dois vazios = nao existe."""
    if o.acao in ("apagar_tudo", "desligar_tudo"):
        quais = {"light"} if o.acao == "apagar_tudo" else {"light", "media_player", "climate", "fan"}
        return [d for d in todos if (d.luz or d.dominio in quais) and o.alvo <= d.palavras and not sensivel(d, todos)], []
    cand = [d for d in todos if d.dominio in _DOMINIOS[o.acao] and o.alvo <= d.palavras | ({"modo"} if o.acao == "cena" else set())]
    if o.acao in ("abrir", "fechar", "trancar") and any(d.dominio != "lock" for d in cand):
        cand = [d for d in cand if (d.dominio == "lock") == (o.acao == "trancar")] or cand
    if len(cand) < 2 or o.todos:
        return cand, []
    for igual in (lambda d: d.no_nome == o.alvo, lambda d: d.no_nome | palavras(d.comodo) == o.alvo):
        if len(exatos := [d for d in cand if igual(d)]) == 1:
            return exatos, []
    return [], cand


# ── Dizer ────────────────────────────────────────────────────────────────────

_ELA = {"luz", "tv", "tomada", "cortina", "porta", "fechadura", "garagem", "luminaria", "cafeteira", "cena", "caixa", "fita", "lampada",
        "televisao", "persiana", "smart"}
_ELE = {"abajur", "ar", "ventilador", "portao", "lustre", "spot", "led", "forno", "fogao", "plafon", "alarme", "umidificador", "aquecedor", "som",
        "interruptor"}


def _genero(d: Aparelho) -> str:
    p = next(iter(palavras(d.nome.split()[0]) if d.nome else ()), "")
    return "a" if p in _ELA else "o" if p in _ELE else ""


def chamar(d: Aparelho) -> str:
    g = _genero(d)
    n = d.nome if not g or d.nome[:2].isupper() else d.nome[:1].lower() + d.nome[1:]
    return f"{g} {n}" if g else n


def _fim(d: Aparelho) -> str:
    return _genero(d) or "o"


def lista(nomes: list[str]) -> str:
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1] if nomes else ""


def maiuscula(t: str) -> str:
    return t[:1].upper() + t[1:]


def situacao(d: Aparelho) -> str:
    f = _fim(d)
    if d.fora:
        return "sem conexão"
    if d.dominio == "lock":
        return {"locked": f"trancad{f}", "unlocked": f"destrancad{f}", "locking": "trancando", "unlocking": "destrancando",
                "jammed": f"emperrad{f}"}.get(d.estado, d.estado)
    if d.dominio in ("cover", "valve"):
        return {"open": f"abert{f}", "closed": f"fechad{f}", "opening": "abrindo", "closing": "fechando"}.get(d.estado, d.estado)
    if d.dominio == "alarm_control_panel":
        return {"disarmed": "desarmado", "triggered": "disparado", "arming": "armando", "pending": "esperando o código"}.get(d.estado, "armado")
    if not d.ligado:
        return f"apagad{f}" if d.luz else f"desligad{f}"
    base = f"aces{f}" if d.luz else f"ligad{f}"
    if d.dominio == "light" and (b := d.attrs.get("brightness")) and round(b / 2.55) < 100:
        base += f" em {round(b / 2.55)}%"
    if d.dominio == "climate" and d.attrs.get("temperature") is not None:
        base += f" em {graus(d.attrs['temperature'])}"
    if d.dominio == "media_player" and d.attrs.get("volume_level") is not None:
        base += f", volume {round(d.attrs['volume_level'] * 100)}"
    return base


def graus(n) -> str:
    return f"{float(n):.1f}".removesuffix(".0").replace(".", ",") + (" grau" if float(n) == 1 else " graus")


# ── Mandar e conferir ────────────────────────────────────────────────────────

class NaoDa(Exception):
    """Este aparelho nao faz isso; a mensagem diz por que."""


@dataclass
class Passo:
    servicos: list[tuple[str, str, dict]]        # dominio, servico, dados
    feito: object                                # (Aparelho) -> bool
    disse: str                                   # "Acendi {}"
    ja: str = ""                                 # "já estava acesa"


def _tem(d: Aparelho, bit: int) -> bool:
    f = d.attrs.get("supported_features")
    return not isinstance(f, int) or bool(f & bit)


def _modos(d: Aparelho) -> set[str]:
    m = d.attrs.get("supported_color_modes")
    return set(m) if isinstance(m, (list, tuple)) else set()


def _matiz(rgb) -> tuple[float, float]:
    h, s, _ = colorsys.rgb_to_hsv(*(max(0, min(255, float(c))) / 255 for c in rgb[:3]))
    return h * 360, s


def _na_cor(rgb):
    def confere(d: Aparelho) -> bool:
        atual = d.attrs.get("rgb_color")
        if not d.ligado or not isinstance(atual, (list, tuple)) or len(atual) < 3:
            return False
        (h, s), (h2, s2) = _matiz(rgb), _matiz(atual)
        return s2 < 0.35 if s < 0.1 else s2 > 0.3 and min(abs(h - h2), 360 - abs(h - h2)) <= 25
    return confere


def passo(o: Ordem, d: Aparelho) -> Passo:
    dom, f, a = d.dominio, _fim(d), o.acao
    if a in ("ligar", "desligar", "apagar_tudo", "desligar_tudo"):
        return _liga(d, a == "ligar")
    if a in ("brilho", "brilho_delta"):
        if _modos(d) and _modos(d) <= {"onoff"}:
            raise NaoDa("não regula o brilho")
        atual = round((d.attrs.get("brightness") or 0) / 2.55) if d.ligado else 0
        n = int(o.valor) if a == "brilho" else max(1, min(100, atual + int(o.valor)))
        if a == "brilho" and n == 0:
            return _liga(d, False)
        if not 0 <= n <= 100:
            raise NaoDa("só aceita brilho de 0 a 100%")
        return Passo([("light", "turn_on", {"brightness_pct": n})], lambda x: x.ligado and abs((x.attrs.get("brightness") or 0) / 2.55 - n) <= 4,
                     f"Deixei {{}} em {n}%")
    if a == "cor":
        return _cor(d, str(o.valor))
    if a in ("temp", "temp_delta"):
        return _temperatura(o, d)
    if a in ("volume", "volume_delta", "mudo"):
        return _volume(o, d)
    if a == "cena":
        return Passo([("scene", "turn_on", {})], lambda x: x.estado != d.estado, "Ativei a cena {}")
    if a in ("armar", "desarmar"):
        if a == "armar":
            return Passo([(dom, "alarm_arm_away", {})], lambda x: x.estado.startswith("armed") or x.estado == "arming", "Armei {}",
                         "já estava armado" if d.estado.startswith("armed") else "")
        return Passo([(dom, "alarm_disarm", {})], lambda x: x.estado == "disarmed", "Desarmei {}", "já estava desarmado" if d.estado == "disarmed" else "")
    if dom == "lock":
        tranca = a in ("trancar", "fechar")
        alvo = "locked" if tranca else "unlocked"
        return Passo([("lock", "lock" if tranca else "unlock", {})], lambda x: x.estado == alvo or (not tranca and x.estado == "open"),
                     "Tranquei {}" if tranca else "Destranquei {}", f"já estava {'' if tranca else 'des'}trancad{f}" if d.estado == alvo else "")
    abre = a == "abrir"
    certos = ("open", "opening") if abre else ("closed", "closing")
    serv = ("open_" if abre else "close_") + ("cover" if dom == "cover" else "valve")
    return Passo([(dom, serv, {})], lambda x: x.estado in certos, "Abri {}" if abre else "Fechei {}",
                 f"já estava {'abert' if abre else 'fechad'}{f}" if d.estado == certos[0] else "")


def _liga(d: Aparelho, liga: bool) -> Passo:
    dom, f = d.dominio, _fim(d)
    if d.luz:
        disse, ja = ("Acendi {}", f"aces{f}") if liga else ("Apaguei {}", f"apagad{f}")
    else:
        disse, ja = ("Liguei {}", f"ligad{f}") if liga else ("Desliguei {}", f"desligad{f}")
    serv: tuple[str, str, dict] = (dom, "turn_on" if liga else "turn_off", {})
    if dom == "media_player" and not _tem(d, 128 if liga else 256):
        raise NaoDa(f"não aceita ser {ja} pelo Home Assistant")
    if dom == "climate":
        modos = [m for m in d.attrs.get("hvac_modes") or [] if m != "off"]
        if not liga:
            serv = (dom, "set_hvac_mode", {"hvac_mode": "off"})
        elif modos:
            serv = (dom, "set_hvac_mode", {"hvac_mode": "cool" if "cool" in modos else modos[0]})
    return Passo([serv], lambda x: not x.fora and x.ligado == liga, disse, f"já estava {ja}" if d.ligado == liga else "")


def _cor(d: Aparelho, qual: str) -> Passo:
    modos = _modos(d)
    colorida = bool(modos & {"hs", "rgb", "rgbw", "rgbww", "xy"})
    if qual in BRANCOS:
        k = BRANCOS[qual]
        nome = {"quente": "branco quente", "frio": "branco frio", "neutro": "branco"}[qual]
        if "color_temp" in modos:
            k = max(int(d.attrs.get("min_color_temp_kelvin") or k), min(int(d.attrs.get("max_color_temp_kelvin") or k), k))
            return Passo([("light", "turn_on", {"color_temp_kelvin": k})],
                         lambda x: x.ligado and abs((x.attrs.get("color_temp_kelvin") or 0) - k) <= 300, f"Deixei {{}} em {nome}")
        rgb = {"quente": (255, 214, 170), "frio": (235, 242, 255), "neutro": (255, 255, 255)}[qual]
    else:
        nome, rgb = CORES[qual]
    if not colorida:
        raise NaoDa("não muda de cor")
    return Passo([("light", "turn_on", {"rgb_color": list(rgb)})], _na_cor(rgb), f"Deixei {{}} em {nome}")


def _temperatura(o: Ordem, d: Aparelho) -> Passo:
    if o.acao == "temp_delta":
        if not d.ligado or d.attrs.get("temperature") is None:
            raise NaoDa(f"está desligad{_fim(d)}" if not d.ligado else "não informa a temperatura marcada")
        n = float(d.attrs["temperature"]) + int(o.valor)
    else:
        n = float(o.valor)
    menor, maior = float(d.attrs.get("min_temp") or 16), float(d.attrs.get("max_temp") or 30)
    if not menor <= n <= maior:
        raise NaoDa(f"só vai de {graus(menor).split()[0]} a {graus(maior)}")
    antes = [] if d.ligado else _liga(d, True).servicos
    return Passo([*antes, ("climate", "set_temperature", {"temperature": int(n) if n == int(n) else n})],
                 lambda x: x.ligado and x.attrs.get("temperature") is not None and abs(float(x.attrs["temperature"]) - n) < 0.6,
                 f"Deixei {{}} em {graus(n)}")


def _volume(o: Ordem, d: Aparelho) -> Passo:
    if not d.ligado:
        raise NaoDa(f"está desligad{_fim(d)}")
    if o.acao == "mudo":
        mudo = bool(o.valor)
        return Passo([("media_player", "volume_mute", {"is_volume_muted": mudo})], lambda x: bool(x.attrs.get("is_volume_muted")) == mudo,
                     "Tirei o som d{}" if mudo else "Voltei o som d{}", ("já estava sem som" if mudo else "já estava com som")
                     if "is_volume_muted" in d.attrs and bool(d.attrs["is_volume_muted"]) == mudo else "")
    atual = d.attrs.get("volume_level")
    if o.acao == "volume_delta" and (atual is None or not _tem(d, 4)):
        sobe = int(o.valor) > 0
        return Passo([("media_player", "volume_up" if sobe else "volume_down", {})] * 3,
                     lambda x: atual is not None and (x.attrs.get("volume_level") or 0) != atual, f"{'Aumentei' if sobe else 'Abaixei'} o volume d{{}}")
    if not _tem(d, 4):
        raise NaoDa("não aceita um volume exato; diga aumenta ou abaixa")
    n = int(o.valor) if o.acao == "volume" else max(0, min(100, round(atual * 100) + int(o.valor)))
    if n > 100:
        raise NaoDa("só aceita volume de 0 a 100")
    return Passo([("media_player", "volume_set", {"volume_level": n / 100})], lambda x: abs((x.attrs.get("volume_level") or 0) * 100 - n) <= 3,
                 f"Deixei o volume d{{}} em {n}")


def _esperar(conferir: dict[str, object], prazo: float) -> tuple[dict[str, Aparelho], set[str]]:
    """Le ate todos confirmarem ou o prazo acabar. -> (estado de agora, os confirmados)."""
    fim, agora, certos = time.monotonic() + prazo, {}, set()
    while True:
        try:
            agora = {d.id: d for d in ler() if d.id in conferir}
            certos = {i for i, f in conferir.items() if i in agora and f(agora[i])}
        except ha.ErroCasa:
            pass                                 # um tropeco da rede: tenta de novo ate o prazo
        if len(certos) == len(conferir) or time.monotonic() >= fim:
            return agora, certos
        time.sleep(INTERVALO)


def _enviar(servicos: list[tuple[str, tuple[str, str, dict]]]) -> dict[str, str]:
    """Mesmo servico para varios vira uma chamada so. -> {id: erro}."""
    grupos: dict[str, tuple[tuple, list[str]]] = {}
    for i, s in servicos:
        grupos.setdefault(repr(s), (s, []))[1].append(i)
    erros = {}
    for (dom, nome, dados), ids in grupos.values():
        try:
            ha.servico(dom, nome, ids, dados)
        except ha.ErroCasa as e:
            erros.update(dict.fromkeys(ids, str(e)))
    return erros


def fazer(pares: list[tuple[Ordem, list[Aparelho]]], todos: list[Aparelho]) -> tuple[bool, str, object]:
    """Manda, confere e conta. -> (algo deu certo, texto, desfazer ou None)."""
    linhas: list[str] = []
    ruins: list[str] = []
    voltar: list[Aparelho] = []
    ok = False
    for o, ds in pares:
        em_massa = len(ds) > 1
        passos: dict[str, Passo] = {}
        ja: list[str] = []
        for d in ds:
            if d.fora:
                ruins.append(f"{chamar(d)} está sem conexão")
                continue
            try:
                p = passo(o, d)
            except NaoDa as e:
                if not (em_massa and o.acao.endswith("_tudo")):
                    ruins.append(f"{chamar(d)} {e}")
                continue
            if p.ja:
                ja.append(f"{chamar(d)} {p.ja}")
            else:
                passos[d.id] = p
        por_id = {d.id: d for d in ds}
        if ja and not em_massa:
            linhas.append(ja[0])
            ok = True
        if not passos:
            if em_massa and ja:
                linhas.append("já estava tudo assim")
                ok = True
            continue
        antes = _membros(ds, todos) if o.acao == "cena" else [por_id[i] for i in passos]
        erros: dict[str, str] = {}
        for n in range(max(len(p.servicos) for p in passos.values())):
            erros |= _enviar([(i, p.servicos[n]) for i, p in passos.items() if n < len(p.servicos) and i not in erros])
        conferir = {i: p.feito for i, p in passos.items() if i not in erros}
        prazo = max((PRAZO.get(por_id[i].dominio, PRAZO_LONGO) for i in conferir), default=0)
        agora, certos = _esperar(conferir, min(prazo, 4) if o.acao == "cena" else prazo) if conferir else ({}, set())
        for msg in dict.fromkeys(erros.values()):
            ruins.append(f"{lista([chamar(por_id[i]) for i, e in erros.items() if e == msg])}: {msg[0].lower() + msg[1:].rstrip('.')}")
        for i in conferir:
            if i not in certos:
                x = agora.get(i)
                ruins.append(f"mandei, mas {chamar(por_id[i])} não confirmou" + (f": continua {situacao(x)}" if x and o.acao != "cena" else ""))
        feitos = [i for i in passos if i in certos]
        if feitos:
            ok = True
            frases: dict[str, list[str]] = {}
            for i in feitos:
                nome = por_id[i].nome if o.acao == "cena" else chamar(por_id[i])
                frases.setdefault(passos[i].disse, []).append(nome)
            for f, nomes in frases.items():
                linhas.append(f.format(lista(nomes)) if not re.search(r"\bd\{\}", f) else _de(f, nomes))
        voltar += [a for a in antes if a.id in certos or o.acao == "cena" and feitos]
    texto = ". ".join(maiuscula(x) for x in linhas)
    if ruins:
        texto += (". " if texto else "") + ("Só que " if texto else "Não deu, senhor: ") + "; ".join(ruins)
    reversivel = [a for a in voltar if not sensivel(a, todos)]
    volta = (lambda: restaurar(reversivel)) if reversivel else None
    return ok, (texto + (", senhor." if linhas and not ruins else ".")) if texto else "Não havia nada para mudar, senhor.", volta


def _de(frase: str, nomes: list[str]) -> str:
    """"o volume d{}" + "a TV" = "da TV"; sem artigo, "de Echo"."""
    return frase.replace("d{}", lista(["d" + n if re.match(r"[ao] ", n) else "de " + n for n in nomes]))


def _membros(cenas: list[Aparelho], todos: list[Aparelho]) -> list[Aparelho]:
    ids = {str(i) for c in cenas for i in (c.attrs.get("entity_id") or [])}
    return [d for d in todos if d.id in ids and d.dominio in LIGAVEIS and not d.fora]


# ── Voltar ───────────────────────────────────────────────────────────────────

def _como_antes(d: Aparelho) -> list[tuple[str, str, dict]]:
    a, dom = d.attrs, d.dominio
    if dom == "cover":
        return [(dom, "open_cover" if d.estado in ("open", "opening") else "close_cover", {})]
    if dom == "climate":
        s = [(dom, "set_hvac_mode", {"hvac_mode": d.estado})]
        return s + ([(dom, "set_temperature", {"temperature": a["temperature"]})] if d.ligado and a.get("temperature") is not None else [])
    if not d.ligado:
        return [(dom, "turn_off", {})]
    if dom == "light":
        dados = {"brightness": a["brightness"]} if a.get("brightness") else {}
        if a.get("color_mode") == "color_temp" and a.get("color_temp_kelvin"):
            dados["color_temp_kelvin"] = a["color_temp_kelvin"]
        elif a.get("color_mode") in ("hs", "rgb", "rgbw", "rgbww", "xy") and a.get("rgb_color"):
            dados["rgb_color"] = list(a["rgb_color"])
        return [(dom, "turn_on", dados)]
    if dom == "media_player":
        s = [(dom, "turn_on", {})]
        if a.get("volume_level") is not None:
            s.append((dom, "volume_set", {"volume_level": a["volume_level"]}))
        if "is_volume_muted" in a:
            s.append((dom, "volume_mute", {"is_volume_muted": bool(a["is_volume_muted"])}))
        return s
    return [(dom, "turn_on", {})]


def _voltou(antes: Aparelho):
    def confere(x: Aparelho) -> bool:
        if antes.dominio in ("cover", "climate"):
            certo = x.estado == antes.estado or (x.estado, antes.estado) in (("opening", "open"), ("closing", "closed"))
        else:
            certo = not x.fora and x.ligado == antes.ligado
        if not certo or not antes.ligado:
            return certo
        for chave, folga in (("brightness", 10), ("temperature", 0.6), ("volume_level", 0.03)):
            if antes.attrs.get(chave) is not None and abs(float(x.attrs.get(chave) or 0) - float(antes.attrs[chave])) > folga:
                return False
        return True
    return confere


def restaurar(antes: list[Aparelho]) -> None:
    """Volta cada um ao que era. RuntimeError explica o que nao voltou."""
    try:
        atuais = {d.id: d for d in ler()}
    except ha.ErroCasa as e:
        raise RuntimeError(str(e).rstrip(".")) from None
    listas = {}
    for d in antes:
        s = _como_antes(d)
        if d.dominio == "media_player" and d.ligado and d.id in atuais and atuais[d.id].ligado:
            s = s[1:]                            # ja esta ligada: "ligar" de novo troca a entrada em algumas TVs
        listas[d.id] = s
    for n in range(max(map(len, listas.values()), default=0)):
        _enviar([(i, s[n]) for i, s in listas.items() if n < len(s)])
    _, certos = _esperar({d.id: _voltou(d) for d in antes}, max(PRAZO.get(d.dominio, PRAZO_LONGO) for d in antes))
    if len(certos) < len(antes):
        raise RuntimeError(f"{lista([chamar(d) for d in antes if d.id not in certos])} não voltou ao que era")
