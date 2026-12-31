"""Tom conforme a hora: de noite a voz fica mais baixa e mais lenta.

    JARVIS_NOITE=22-7 (aceita 22:30-6:45; 0 desliga)

O que o Senhor pede ("fala mais baixo", "sussurra", "voz normal") fica guardado e
vale mais que a hora. Ela fala a resposta inteira, de dia e de noite; "fala só o
resumo" encurta para as 2 primeiras frases ate "fala a resposta completa". "Modo silencioso" deixa a resposta so na tela ate "pode
falar" ou o fim do periodo; lembrete e alarme falam sempre. So volume e ritmo
mudam, dentro de limites: o timbre e sempre o mesmo e, de dia, nada muda.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta

import extras
from services.ferramentas import _norm

NOME = "tom"
log = logging.getLogger("jarvis.tom")
relogio = datetime.now                          # os testes trocam

NOITE_PADRAO = (22 * 60, 7 * 60)
NOITE_VOLUME, NOITE_RITMO = -30, -8             # em %, somados aos do perfil
PASSO_VOLUME, PASSO_RITMO = 25, 12
SUSSURRO_VOLUME, SUSSURRO_RITMO = -55, -12
PISO_VOLUME = -60                               # abaixo disso some no ventilador do PC
MAX_RITMO = 24
RITMO_MIN, RITMO_MAX = -30, 35                  # no total: alem disso a voz vira caricatura
FRASES_RESUMO = 2


# ── A noite ──────────────────────────────────────────────────────────────────

_HORA = r"(\d{1,2})(?:[:h](\d{2}))?h?"


def periodo() -> tuple[int, int] | None:
    """(inicio, fim) da noite em minutos; None = sem modo noturno."""
    v = os.getenv("JARVIS_NOITE", "").strip().lower()
    if not v:
        return NOITE_PADRAO
    if v in ("0", "nao", "não", "off", "false"):
        return None
    m = re.fullmatch(rf"{_HORA}\s*-\s*{_HORA}", v)
    if m:
        ini, fim = (int(h) * 60 + int(mi or 0) for h, mi in (m.group(1, 2), m.group(3, 4)))
        if ini < 1440 and fim <= 1440 and int(m[2] or 0) < 60 and int(m[4] or 0) < 60:
            return None if ini == fim % 1440 else (ini, fim % 1440)
    log.warning("[TOM] JARVIS_NOITE=%r nao entendido (exemplo: 22-7); usando o padrao", v)
    return NOITE_PADRAO


def de_noite(agora: datetime | None = None) -> bool:
    p = periodo()
    if not p:
        return False
    agora = agora or relogio()
    m = agora.hour * 60 + agora.minute
    return p[0] <= m < p[1] if p[0] < p[1] else m >= p[0] or m < p[1]


def _fim_do_periodo(agora: datetime) -> datetime:
    """Quando a noite acaba ou, de dia, quando ela comeca."""
    p = periodo()
    alvo = 0 if not p else p[1] if de_noite(agora) else p[0]
    fim = agora.replace(hour=alvo // 60, minute=alvo % 60, second=0, microsecond=0)
    return fim if fim > agora else fim + timedelta(days=1)


# ── O que o Senhor pediu ─────────────────────────────────────────────────────

_TABELA = "CREATE TABLE IF NOT EXISTS estado (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"


def _ler() -> dict[str, str]:
    if not (extras.pasta_dados() / "tom.db").is_file():
        return {}
    with extras.banco("tom", _TABELA) as c:
        return dict(c.execute("SELECT chave, valor FROM estado"))


def _gravar(**mudou) -> None:
    """None apaga a chave."""
    with extras.banco("tom", _TABELA) as c:
        for k, v in mudou.items():
            if v is None:
                c.execute("DELETE FROM estado WHERE chave=?", (k,))
            else:
                c.execute("INSERT OR REPLACE INTO estado VALUES (?, ?)", (k, str(v)))


def silencioso(e: dict | None = None) -> bool:
    ate = (_ler() if e is None else e).get("silencio_ate")
    return bool(ate) and relogio().timestamp() < float(ate)


def so_resumo(e: dict | None = None) -> bool:
    return (_ler() if e is None else e).get("tamanho") == "resumo"


def _noturno(e: dict) -> bool:
    return "normal" not in e and de_noite()


def _ajuste(e: dict) -> tuple[int, int]:
    """(volume, ritmo) de agora: o pedido do Senhor, senao a hora."""
    vol, ritmo = (NOITE_VOLUME, NOITE_RITMO) if _noturno(e) else (0, 0)
    return int(e.get("volume", vol)), int(e.get("ritmo", ritmo))


# ── Os pedidos ───────────────────────────────────────────────────────────────

_AR = r"(?:a|e|ar|asse)"                       # pedido; "falou mais alto" e historia
_FALA = rf"(?:(?:fal|convers){_AR}|respond(?:a|e|er))"
_POUCO = r"(?:(?:um pouco|um pouquinho|bem|muito) )?"
_VOZ = r"(?:a |sua |a sua |tua |a tua )?voz"
_ANTES = (r"(?:(?:ei |ok |oi )?(?:friday|jarvis) )?(?:por favor )?"
          r"(?:(?:voce )?(?:pode|consegue|poderia) |(?:eu )?(?:quero|queria|preciso) que voce |da pra (?:voce )?)?")
_DEPOIS = (r"(?: (?:por favor|agora|ai|comigo|pra mim|friday|jarvis|senhora))*"
           r"(?: (?:que|porque|pois) .{2,60}\b(?:dormindo|dormir|dormiu|tarde|noite|madrugada|reuniao|aula|ligacao))?")


def _rx(corpo: str) -> re.Pattern:
    return re.compile(f"{_ANTES}(?:{corpo}){_DEPOIS}")


_PEDIDOS = (
    ("baixo", _rx(rf"{_FALA} {_POUCO}(?:mais )?{_POUCO}(?:baixo|baixinho)|(?:(?:abaix|baix){_AR}|diminu(?:a|i|ir)) {_POUCO}{_VOZ}"
                  rf"|{_VOZ} mais baix[ao]")),
    ("alto", _rx(rf"{_FALA} {_POUCO}mais {_POUCO}alto|(?:(?:aument|levant){_AR}|sob[ea]|subir) {_POUCO}{_VOZ}|{_VOZ} mais alt[ao]")),
    ("devagar", _rx(rf"{_FALA} {_POUCO}(?:mais )?{_POUCO}(?:devagar|lento|pausado|devagarinho)|{_VOZ} mais lenta")),
    ("rapido", _rx(rf"{_FALA} {_POUCO}(?:mais )?{_POUCO}(?:rapido|depressa|ligeiro)|{_VOZ} mais rapida")),
    ("sussurro", _rx(rf"(?:sussurr|cochich){_AR}|fal{_AR} (?:sussurrando|cochichando)|modo sussurro")),
    ("normal", _rx(rf"(?:(?:volt|fal|us){_AR} )?(?:pra |para |com |a |com a |pra a )?(?:sua )?voz normal"
                   rf"|fal{_AR} normal(?:mente)?|volt{_AR} a falar normal(?:mente)?")),
    ("automatico", _rx(rf"(?:volt{_AR} )?(?:com |pra |para |a )?(?:a )?(?:voz|tom) automatic[ao]")),
    ("resumo", _rx(rf"{_FALA} (?:so|somente|apenas) (?:com )?(?:o |um )?resumo|{_FALA} (?:menos|resumido|mais curto|mais resumido)"
                   r"|(?:respostas?|falas?) (?:mais )?(?:curtas?|resumidas?)|seja (?:mais )?breve|(?:entra (?:no|em) )?modo resumo")),
    ("completa", _rx(rf"{_FALA} (?:tudo|(?:a |as )?respostas? (?:completas?|inteiras?|toda)|completo|inteiro|ate o (?:fim|final))"
                     r"|(?:as )?respostas? (?:completas?|inteiras?)|(?:nao|para de|pare de) (?:me )?(?:cort(?:a|e|ar)|resum(?:a|e|ir))(?: (?:a|as) (?:fala|respostas?))?"
                     r"|(?:sai|saia|sair) do modo resumo")),
    ("silencio", _rx(rf"(?:(?:(?:ativ|lig|entr|coloc|us){_AR}|fi(?:ca|que|car)) (?:em |no |o )?)?modo (?:silencioso|silencio)"
                     r"|fi(?:ca|que|car) (?:quiet[ao]|calad[ao]|em silencio)|(?:mostr{_AR}|respond(?:a|e|er)) so na tela"
                     rf"|so (?:mostr{_AR}|respond(?:a|e|er)) na tela")),
    ("falar", _rx(rf"(?:ja )?pode (?:voltar a )?falar|volt{_AR} a falar"
                  rf"|(?:sai|sair|saia|(?:desativ|desligu?|tir){_AR}) (?:do |o )?modo (?:silencioso|silencio)")),
)


def pedido(pergunta: str) -> str | None:
    if not pergunta or len(pergunta) > 140:
        return None
    t = re.sub(r"\s+", " ", re.sub(r"[,.!;:?]+", " ", _norm(pergunta))).strip()
    return next((nome for nome, rx in _PEDIDOS if rx.fullmatch(t)), None)


def _horario(d: datetime) -> str:
    h = f"{d.hour}h{d.minute:02d}" if d.minute else f"{d.hour}h"
    return f"{'a' if d.hour == 1 else 'as'} {h}"


def _mudar(qual: str) -> str:
    e = _ler()
    vol, ritmo = _ajuste(e)
    if qual in ("baixo", "alto"):
        novo = max(PISO_VOLUME, min(0, vol + (PASSO_VOLUME if qual == "alto" else -PASSO_VOLUME)))
        if novo == vol:
            return ("Já estou no volume cheio da minha voz, senhor. Para mais, diga: aumenta o volume." if qual == "alto"
                    else "Mais baixo que isso o senhor não me ouviria.")
        _gravar(volume=novo)
        return f"Certo, senhor. Falo mais {qual}."
    if qual in ("devagar", "rapido"):
        novo = max(-MAX_RITMO, min(MAX_RITMO, ritmo + (PASSO_RITMO if qual == "rapido" else -PASSO_RITMO)))
        como = "rápido" if qual == "rapido" else qual
        if novo == ritmo:
            return f"Mais {como} que isso ficaria difícil de entender, senhor."
        _gravar(ritmo=novo)
        return f"Certo, senhor. Falo mais {como}."
    if qual == "sussurro":
        _gravar(volume=SUSSURRO_VOLUME, ritmo=SUSSURRO_RITMO)
        return "Falo bem baixinho, senhor."
    if qual == "resumo":
        _gravar(tamanho="resumo")
        return "Certo, senhor. Falo só o resumo. Para ouvir tudo de novo, diga: fala a resposta completa."
    if qual == "completa":
        _gravar(tamanho=None)
        return "Certo, senhor. Falo as respostas até o fim."
    if qual == "silencio":
        fim = _fim_do_periodo(relogio())
        _gravar(silencio_ate=fim.timestamp())
        return (f"Modo silencioso até {_horario(fim)}, senhor: respondo só na tela. "
                "Lembretes e alarmes continuam falando. Para voltar, diga: pode falar.")
    # de dia, "voz normal" so desfaz os pedidos: guardar mataria o modo noturno sem ele notar
    fica = qual == "normal" and de_noite()
    _gravar(volume=None, ritmo=None, silencio_ate=None, normal=1 if fica else None)
    if qual == "automatico":
        return "Voz no automático, senhor: mais baixa só de noite."
    return ("Voz normal, senhor, mesmo de noite. Para eu voltar a baixar sozinha, diga: voz automática." if fica
            else "Voz normal, senhor.")


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    qual = pedido(pergunta)
    if not qual or (sessao or "").startswith("prova-"):
        return None
    if qual == "falar":
        if not silencioso():
            return None                         # "pode falar" no meio da conversa e so conversa
        _gravar(silencio_ate=None)
        r = "Voltei a falar, senhor."
    else:
        r = _mudar(qual)
    return r, r


# ── Lembrete e alarme: falam sempre, inteiros ────────────────────────────────

LEMBRETE_S = 120
_LEMBRETE = re.compile(r"senhor, (?:lembrete\b|o tempo do timer)")
_sempre: dict[str, float] = {}


def sempre_falar(texto: str) -> None:
    """Aviso que nao tem cara de lembrete ("tomar remédio") mas e um."""
    agora = time.time()
    for t in [t for t, q in _sempre.items() if agora - q > LEMBRETE_S]:
        _sempre.pop(t, None)
    _sempre[_norm(texto)] = agora


def _e_lembrete(texto: str) -> bool:
    t = _norm(texto)
    if _LEMBRETE.match(t):
        return True
    # a tela pede a fala em pedacos: "...ligar pro Dr." e depois "João às 8h."
    agora, t = time.time(), t.rstrip(" .!")
    if len(t) < 3:
        return False
    if any(t in dito for dito, q in list(_sempre.items()) if agora - q <= LEMBRETE_S):
        return True
    from services import lembretes
    d = lembretes._ativo_disparo()
    return bool(d) and agora - d["ts"] <= LEMBRETE_S and t in _norm(d["texto"])


# ── Fala curta ───────────────────────────────────────────────────────────────

NA_TELA = "O resto está na tela, senhor."
SEM_TELA = "Isso é um resumo, senhor."          # janela fechada: nao ha tela para olhar
_AVISOS = (NA_TELA, SEM_TELA)
_PEDACO = re.compile(r"[^\n]+?[.!?…]+[\"'”’)]*(?=\s|$)\s*|[^\n]+\s*|\n+")
_ABREVIADO = re.compile(r"(?:\b(?:dr|dra|sr|sra|srta|prof|profa|eng|av|r|n|no|art|pag|tel|ex|etc|vs|min|jan|fev|mar|abr|"
                        r"jun|jul|ago|set|out|nov|dez|[a-z])|^\s*\d{1,3})\.\s*$", re.I)
_NAO_CORTA = re.compile(
    r"\d|\?|\b(?:dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|quatorze|catorze|quinze|dezesseis|"
    r"dezessete|dezoito|dezenove|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzent\w+|mil|"
    r"milhao|milhoes|meia[- ]noite|meio[- ]dia|meia hora|amanha|lembretes?|alarmes?|timer|"
    r"confirm\w*|autoriz\w*|diga sim|cuidado|atencao|alerta|risco|perig\w+|senhas?|golpe|virus|invas\w+|suspeit\w+|"
    r"vazou|vazamento|irreversivel|para sempre|permanente\w*|desfazer|desfeit\w|emergencia|incendio|urgente)\b")


def _frases(texto: str) -> list[str]:
    juntas: list[str] = []
    for p in _PEDACO.findall(texto):
        if juntas and (not p.strip() or _ABREVIADO.search(juntas[-1])):
            juntas[-1] += p
        else:
            juntas.append(p)
    return juntas


def _protegida(frase: str) -> bool:
    return bool(_NAO_CORTA.search(_norm(re.sub(r"^\s*\d{1,3}[.)]\s+", "", frase))))    # "3. " e so marcador de lista


def _tem_tela() -> bool:
    manager = getattr(sys.modules.get("main"), "manager", None)
    return manager is None or bool(manager.active)


def encurtar(texto: str) -> str:
    """As 2 primeiras frases e, das outras, so as que nao podem faltar."""
    if "```" in texto:
        return texto                            # a tela ja troca o codigo por uma frase
    fica, fora, onde, avisou = [], [], None, False
    for f in _frases(texto):
        if f.strip() in _AVISOS:
            onde, avisou = len(fica), True
        elif len(fica) < FRASES_RESUMO or _protegida(f):
            fica.append(f)
        else:
            fora.append(f)
            onde = len(fica)
    aviso = NA_TELA if _tem_tela() else SEM_TELA
    if onde is None or not (avisou or len("".join(fora)) > len(aviso)):
        return texto                            # cortar menos que o aviso so alongaria
    # no lugar do corte: pergunta no fim continua no fim, e a tela ouve a resposta
    fica.insert(onde, aviso + " ")
    return " ".join(f.strip() for f in fica)


def _abertura(texto: str) -> str:
    """A saudacao de quando a janela abre: o cumprimento, uma vez por periodo."""
    from routes.intro import saudacao
    agora = relogio()
    if texto != saudacao(agora):
        return texto
    cumprimento, resto = texto.split(". ", 1)
    saudar, _, titulo = cumprimento.partition(", ")
    dia = agora - timedelta(days=1) if agora.hour < 5 else agora     # a noite passa da meia-noite
    periodo_de_agora = f"{dia:%Y-%m-%d} {saudar}"
    if _ler().get("saudou") == periodo_de_agora:
        return f"{resto.rstrip('.')}, {titulo}."
    _gravar(saudou=periodo_de_agora)
    return texto


# ── Ganchos ──────────────────────────────────────────────────────────────────

def ao_falar(texto: str) -> str:
    """Vazio = nao fala (so a tela mostra)."""
    e = _ler()
    if silencioso(e):
        return texto if _e_lembrete(texto) else ""
    texto = _abertura(texto)
    return texto if not so_resumo(e) or _e_lembrete(texto) else encurtar(texto)


def fala_inteira(texto: str) -> str:
    """A resposta toda, antes de a tela pedir o audio frase por frase."""
    return texto if not so_resumo() else encurtar(texto)


def voz(perfil: dict) -> dict:
    vol, ritmo = _ajuste(_ler())
    if ritmo:
        do_perfil = _pct(perfil.get("rate"))
        # perfil que ja nasce fora do limite (ultron) nao e acelerado por isso
        perfil["rate"] = f"{max(min(RITMO_MIN, do_perfil), min(max(RITMO_MAX, do_perfil), do_perfil + ritmo)):+d}%"
    if vol:
        perfil["volume"] = f"{max(PISO_VOLUME, min(0, _pct(perfil.get('volume')) + vol)):+d}%"
    return perfil


def _pct(v: str | None) -> int:
    m = re.fullmatch(r"([+-]?\d+)%", v or "")
    return int(m[1]) if m else 0
