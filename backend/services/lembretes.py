"""Lembretes e timers por voz.

    "me lembra em 20 minutos de tirar o bolo"
    "timer de 5 minutos"
    "me lembra as 15h30 de ligar para o Joao"
    "me lembra amanha as 9 da reunião"
    "quais sao meus lembretes" / "cancela o lembrete do bolo" / "cancela todos os lembretes"

Guardados em SQLite (sobrevivem a reinicio do PC). Um laco em segundo plano
dispara na hora: notificacao na area de trabalho + a interface fala.
Lembrete que venceu com o PC desligado dispara ao ligar, avisando o atraso.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("jarvis.lembretes")

DB = Path(os.getenv("JARVIS_LEMBRETES_DB") or Path(__file__).resolve().parents[1] / "data" / "lembretes.db")


def _conn() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS lembretes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        texto TEXT NOT NULL,
        quando REAL NOT NULL,
        criado REAL NOT NULL,
        feito INTEGER NOT NULL DEFAULT 0)""")
    return c


# ── Numeros e horarios falados ────────────────────────────────────────────────

_NUM = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
    "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14,
    "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19, "vinte": 20,
    "vinte e cinco": 25, "trinta": 30, "quarenta": 40, "quarenta e cinco": 45, "cinquenta": 50,
    "sessenta": 60, "noventa": 90, "meia": 0.5,
}
_N = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, _NUM), key=len, reverse=True)) + r")"


def _valor(x: str) -> float:
    x = x.strip()
    return float(x.replace(",", ".")) if x[0].isdigit() else float(_NUM[x])


def _duracao(t: str) -> tuple[float, int, int] | None:
    """'20 minutos', 'uma hora e meia', '1h30', 'meia hora' -> (segundos, ini, fim)."""
    m = re.search(rf"\b(?:em|daqui a|daqui|dentro de|de|por)\s+({_N}\s*(?:horas?|h|minutos?|min|segundos?|seg|s)\b"
                  rf"(?:\s*(?:e\s+)?(?:{_N}\s*(?:minutos?|min)|meia))?|meia hora|uma hora e meia)", t)
    if not m:
        return None
    exp = m.group(1)
    if exp == "meia hora":
        return 1800, m.start(), m.end()
    if exp == "uma hora e meia":
        return 5400, m.start(), m.end()
    total = 0.0
    for num, unid in re.findall(rf"{_N}\s*(horas?|h|minutos?|min|segundos?|seg|s)\b", exp):
        v = _valor(num)
        total += v * (3600 if unid.startswith("h") else 60 if unid.startswith("m") else 1)
    if re.search(r"\be\s+meia\b", exp):
        total += 1800 if re.search(r"hora|\bh\b", exp) else 30
    return (total, m.start(), m.end()) if total > 0 else None


def _horario(t: str, agora: datetime) -> tuple[datetime, int, int] | None:
    """'as 15h30', 'as 9 da manha', 'amanha as 8', 'meio-dia' -> (datetime, ini, fim)."""
    amanha = bool(re.search(r"\bamanha\b", t))
    m = re.search(rf"\b(?:as|a|ao)\s+(meio[- ]dia|meia[- ]noite|{_N})(?:\s*(?:h|:|horas?)\s*(\d{{1,2}})?)?"
                  r"(?:\s*(?:e\s+(\d{1,2}|meia)))?(?:\s*(?:da|de)\s+(manha|tarde|noite|madrugada))?", t)
    if not m:
        return None
    h_txt = m.group(1)
    if h_txt.startswith("meio"):
        h, mi = 12, 0
    elif h_txt.startswith("meia"):
        h, mi = 0, 0
    else:
        h = int(_valor(h_txt))
        mi = int(m.group(3)) if m.group(3) else 0
        if m.group(4):
            mi = 30 if m.group(4) == "meia" else int(m.group(4))
        if m.group(5) in ("tarde", "noite") and h < 12:
            h += 12
    if not (0 <= h < 24 and 0 <= mi < 60):
        return None
    alvo = agora.replace(hour=h, minute=mi, second=0, microsecond=0)
    if amanha:
        alvo += timedelta(days=1)
    elif alvo <= agora:
        # "as 3" de tarde, se ja passou das 3 da manha e nao disse periodo
        if not m.group(5) and h < 12 and agora.hour < h + 12:
            alvo += timedelta(hours=12)
        else:
            alvo += timedelta(days=1)
    return alvo, m.start(), m.end()


def _texto(t: str, ini: int, fim: int) -> str:
    resto = (t[:ini] + " " + t[fim:])
    resto = re.sub(r"^\s*(?:me\s+)?(?:lembra|lembre|lembrar|avisa|avise|me avise|me avisa|cria|crie|coloca|poe|bota)"
                   r"(?:\s+(?:um|o))?\s*(?:lembrete|timer|alarme|cronometro|temporizador)?\b", " ", resto)
    resto = re.sub(r"^\s*(?:um\s+|o\s+)?(?:lembrete|timer|alarme|cronometro|temporizador)\b", " ", resto)
    resto = re.sub(r"\b(?:amanha|hoje)\b", " ", resto)
    # "cria um lembrete para amanha" sobrava "para" e virava o texto do lembrete
    resto = re.sub(r"^\s*(?:de|que|para|pra|do|da|sobre)(?:\s+|$)", "", resto.strip())
    resto = re.sub(r"\s+(?:de|que|para|pra|do|da|sobre)$", "", resto)
    return re.sub(r"\s+", " ", resto).strip(" ,.")


# ── Entender ──────────────────────────────────────────────────────────────────

def quando_de(t: str, agora: datetime | None = None) -> float | None:
    """So o horario/duracao de uma resposta a "quando?". Sem "em/daqui a", um
    numero de horas e horario: "18 horas" = as 18h, nao daqui a 18 horas."""
    agora = agora or datetime.now()
    t = t.strip()
    so_minutos = re.search(r"\b(minutos?|min|segundos?|seg)\b", t) and not re.search(r"\b(horas?|h)\b", t)
    if re.match(r"(em|daqui|dentro|por)\b", t) or re.match(r"(meia hora|uma hora e meia)$", t) or so_minutos:
        d = _duracao(" " + t if t.startswith(("em", "daqui", "dentro", "por")) else " em " + t)
        return (agora + timedelta(seconds=d[0])).timestamp() if d else None
    h = _horario(" " + t if re.match(r"(as|a|ao|amanha)\b", t) else " as " + t, agora)
    if h:
        return h[0].timestamp()
    d = _duracao(" em " + t)
    return (agora + timedelta(seconds=d[0])).timestamp() if d else None


def _com_acento(texto: str, t: str, original: str | None) -> str:
    """Recorta o texto do lembrete da frase ORIGINAL (com acento): "comprar pao"
    falado pela voz saia "comprar pau". `original` e `t` tem as mesmas posicoes."""
    if not original or len(original) != len(t) or not texto:
        return texto
    i = t.find(texto)
    return original[i:i + len(texto)] if i >= 0 else texto


def entender(t: str, agora: datetime | None = None, original: str | None = None) -> dict | None:
    """t normalizado (minusculo, sem acento); original: a mesma frase com acento."""
    agora = agora or datetime.now()
    if re.search(r"\b(quais|quantos|lista|listar|mostra|tenho)\b.*\b(lembretes?|timers?|alarmes?)\b", t):
        return {"intent": "lembrete_listar"}
    m = re.search(r"\b(?:cancela|cancelar|apaga|apagar|remove|tira|desliga)\s+(?:o |os |a |as |todos os |todos )?"
                  r"(?:lembretes?|timers?|alarmes?|cronometros?)(?:\s+(?:de|do|da|para|pra)\s+(.+))?", t)
    if m:
        tudo = bool(re.search(r"\btodos\b", t))
        return {"intent": "lembrete_cancelar", "sobre": None if tudo else (m.group(1) or "").strip() or None,
                "todos": tudo}
    if not re.search(r"\b(lembra|lembre|lembrar|lembrete|timer|alarme|cronometro|temporizador|me avisa|me avise|avisa)\b", t):
        return None
    # pergunta sobre o assunto ("o que e um lembrete?") nao e pedido
    if re.match(r"^\s*(o que|como|qual|quais|por que|porque|pra que|para que)\b", t):
        return None
    d = _duracao(t)
    if d:
        seg, ini, fim = d
        quando = agora + timedelta(seconds=seg)
    else:
        h = _horario(t, agora)
        if not h:
            # "me lembra de comprar pao": falta QUANDO -> pergunta e guarda o texto
            texto = _com_acento(_texto(t, 0, 0), t, original)
            return {"intent": "perguntar_quando", "texto": texto or "o lembrete que o senhor pediu",
                    "sem_texto": not texto, "amanha": bool(re.search(r"\bamanha\b", t))}
        quando, ini, fim = h
    texto = _com_acento(_texto(t, ini, fim), t, original)
    eh_timer = bool(re.search(r"\b(timer|cronometro|temporizador)\b", t)) and not texto
    return {"intent": "lembrete_criar", "quando": quando.timestamp(),
            "texto": texto or ("o tempo acabou" if eh_timer else "o lembrete que o senhor pediu"),
            "timer": eh_timer}


# ── Executar ──────────────────────────────────────────────────────────────────

def _falar_quando(ts: float, agora: float | None = None) -> str:
    agora = agora or time.time()
    dt, hoje = datetime.fromtimestamp(ts), datetime.fromtimestamp(agora)
    falta = ts - agora
    hora = f"{dt.hour}h{dt.minute:02d}" if dt.minute else f"{dt.hour}h"
    if falta < 3600:
        mins = max(1, round(falta / 60))
        return f"em {mins} minuto{'s' if mins > 1 else ''}, às {hora}"
    if dt.date() == hoje.date():
        return f"hoje às {hora}"
    if dt.date() == (hoje + timedelta(days=1)).date():
        return f"amanhã às {hora}"
    return f"dia {dt.day} às {hora}"


ultimo_id: int | None = None  # para o "desfazer"


def criar(texto: str, quando: float, timer: bool = False) -> str:
    global ultimo_id
    with _conn() as c:
        cur = c.execute("INSERT INTO lembretes (texto, quando, criado) VALUES (?, ?, ?)", (texto, quando, time.time()))
        ultimo_id = cur.lastrowid
    if timer:
        return f"Timer marcado: aviso {_falar_quando(quando)}, senhor."
    if texto == "o lembrete que o senhor pediu":   # pediu sem dizer de que
        return f"Certo. Vou lembrar o senhor {_falar_quando(quando)}."
    return f"Certo. Vou lembrar o senhor de {texto} {_falar_quando(quando)}."


def desfazer_ultimo() -> str | None:
    """Cancela o ultimo lembrete criado (se ainda pendente)."""
    global ultimo_id
    if ultimo_id is None:
        return None
    with _conn() as c:
        r = c.execute("SELECT texto FROM lembretes WHERE id=? AND feito=0", (ultimo_id,)).fetchone()
        if not r:
            return None
        c.execute("UPDATE lembretes SET feito=2 WHERE id=?", (ultimo_id,))
    ultimo_id = None
    return f"Desfeito: cancelei o lembrete de {r[0]}."


def listar() -> str:
    with _conn() as c:
        rows = c.execute("SELECT texto, quando FROM lembretes WHERE feito=0 ORDER BY quando").fetchall()
    if not rows:
        return "O senhor não tem lembretes marcados."
    partes = [(f"um sem descrição {_falar_quando(q)}" if t == "o lembrete que o senhor pediu" else f"{t} {_falar_quando(q)}")
              for t, q in rows[:5]]
    mais = f" E mais {len(rows) - 5}." if len(rows) > 5 else ""
    return f"O senhor tem {len(rows)} lembrete{'s' if len(rows) > 1 else ''}: " + "; ".join(partes) + "." + mais


def _sem_acento(x: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", x.lower()) if not unicodedata.combining(c))


def cancelar(sobre: str | None, todos: bool = False) -> str:
    with _conn() as c:
        rows = c.execute("SELECT id, texto, quando FROM lembretes WHERE feito=0 ORDER BY quando").fetchall()
        if not rows:
            return "Não há lembretes para cancelar, senhor."
        hoje_ = datetime.now().date()
        dia = {"amanha": hoje_ + timedelta(days=1), "hoje": hoje_}.get(_sem_acento(sobre or "").strip())
        if todos:
            alvo = rows
        elif dia:
            # "cancela o lembrete de amanha": pela data, nao pelo texto
            alvo = [r for r in rows if datetime.fromtimestamp(r[2]).date() == dia]
        elif sobre:
            alvo = [r for r in rows if _sem_acento(sobre) in _sem_acento(r[1])]
        else:
            alvo = rows[:1] if len(rows) == 1 else []
        if not alvo:
            if not sobre:
                return f"O senhor tem {len(rows)} lembretes. Qual deles devo cancelar?"
            return f"Não achei lembrete sobre {sobre}, senhor."
        c.executemany("UPDATE lembretes SET feito=2 WHERE id=?", [(r[0],) for r in alvo])
    if len(alvo) == 1:
        if alvo[0][1] == "o lembrete que o senhor pediu":
            return f"Cancelei o lembrete {_falar_quando(alvo[0][2])}."
        return f"Cancelei o lembrete de {alvo[0][1]}."
    return f"Cancelei {len(alvo)} lembretes."


def hoje() -> list[str]:
    """Textos dos lembretes de hoje (para a rotina de bom dia)."""
    fim = datetime.now().replace(hour=23, minute=59, second=59).timestamp()
    with _conn() as c:
        rows = c.execute("SELECT texto, quando FROM lembretes WHERE feito=0 AND quando<=? ORDER BY quando",
                         (fim,)).fetchall()
    return [f"{t} {_falar_quando(q)}" for t, q in rows]


# ── Disparo ───────────────────────────────────────────────────────────────────

def _notificar(titulo: str, corpo: str) -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    icone = Path(__file__).resolve().parents[2] / "deploy" / "linux" / "jarvis.svg"
    try:
        subprocess.Popen(["notify-send", "-u", "critical", "-i", str(icone), titulo, corpo],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def vencidos(agora: float | None = None) -> list[tuple[int, str, float]]:
    agora = agora or time.time()
    with _conn() as c:
        rows = c.execute("SELECT id, texto, quando FROM lembretes WHERE feito=0 AND quando<=? ORDER BY quando",
                         (agora,)).fetchall()
        c.executemany("UPDATE lembretes SET feito=1 WHERE id=?", [(r[0],) for r in rows])
    return rows


def mensagem_de_disparo(texto: str, quando: float, agora: float | None = None) -> str:
    atraso = (agora or time.time()) - quando
    if texto == "o tempo acabou":
        return "Senhor, o tempo do timer acabou."
    if atraso > 300:
        return f"Senhor, lembrete atrasado (era {_falar_quando(quando, quando - 1).split('às ')[-1]}): {texto}."
    return f"Senhor, lembrete: {texto}."


async def laco(falar) -> None:
    """Confere a cada 5 s; `falar(msg)` manda a interface falar."""
    while True:
        try:
            for _id, texto, quando in vencidos():
                msg = mensagem_de_disparo(texto, quando)
                log.info("[LEMBRETE] %s", msg)
                _notificar("JARVIS — lembrete", msg)
                await falar(msg)
        except Exception as e:
            log.warning("[LEMBRETE] falha no disparo: %s", e)
        await asyncio.sleep(5)
