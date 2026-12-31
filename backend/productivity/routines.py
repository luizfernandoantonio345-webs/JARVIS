"""
Rotinas: frase-gatilho -> lista ordenada de acoes.

Passos aceitos (campo "type"):
    open_url  {url}            abre no navegador do PC (so http/https)
    play      {url}            igual a open_url: playlist do Spotify/YouTube
    open_app  {app}            reaproveita actions/open_app.py da v5
    timer     {minutes, label} inicia um timer
    notify    {text}           notificacao do SO + interface
    say       {text}           a Sexta-Feira fala o texto
    wait      {seconds}        pausa (ate 300 s)
    command   {text}           roda um comando de voz da v6 ("iniciar pomodoro")
    routine   {name}           roda outra rotina (profundidade maxima 3)
"""
from __future__ import annotations

import logging
import re
import time
import webbrowser
from typing import Any

from . import store
from .notify import notify

log = logging.getLogger("jarvis.productivity.routines")

STEP_TYPES = ("open_url", "play", "open_app", "timer", "notify", "say", "wait", "command", "routine")
MAX_DEPTH = 3
MAX_STEPS = 30
# open_app da v5 usa shell=True no Windows: so nomes simples chegam a ele.
_SAFE_APP = re.compile(r"^[\w][\w .+\-]{0,60}$", re.UNICODE)


class RoutineError(ValueError):
    pass


def validate_steps(steps: Any) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        raise RoutineError("a rotina precisa de pelo menos um passo")
    if len(steps) > MAX_STEPS:
        raise RoutineError(f"no máximo {MAX_STEPS} passos")
    clean = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict) or st.get("type") not in STEP_TYPES:
            raise RoutineError(f"passo {i}: tipo inválido (use {', '.join(STEP_TYPES)})")
        t = st["type"]
        if t in ("open_url", "play"):
            url = str(st.get("url", "")).strip()
            if not re.match(r"^https?://\S+$", url):
                raise RoutineError(f"passo {i}: a URL precisa começar com http:// ou https://")
            clean.append({"type": t, "url": url})
        elif t == "open_app":
            app = str(st.get("app", "")).strip()
            if not _SAFE_APP.match(app):
                raise RoutineError(f"passo {i}: nome de aplicativo inválido")
            clean.append({"type": t, "app": app})
        elif t == "timer":
            minutes = float(st.get("minutes", 0))
            if not 0 < minutes <= 24 * 60:
                raise RoutineError(f"passo {i}: minutos entre 0 e 1440")
            clean.append({"type": t, "minutes": minutes, "label": str(st.get("label") or "Timer")[:60]})
        elif t in ("notify", "say", "command"):
            text = str(st.get("text", "")).strip()
            if not text:
                raise RoutineError(f"passo {i}: texto obrigatório")
            clean.append({"type": t, "text": text[:300]})
        elif t == "wait":
            seconds = float(st.get("seconds", 0))
            if not 0 < seconds <= 300:
                raise RoutineError(f"passo {i}: a espera deve ficar entre 0 e 300 s")
            clean.append({"type": t, "seconds": seconds})
        elif t == "routine":
            name = str(st.get("name", "")).strip()
            if not name:
                raise RoutineError(f"passo {i}: nome da rotina obrigatório")
            clean.append({"type": t, "name": name})
    return clean


def validate_triggers(triggers: Any) -> list[str]:
    from features.commands import colide_com_v5, normalizar
    out: list[str] = []
    for raw in triggers or []:
        frase = normalizar(str(raw))
        if not frase:
            continue
        hit = colide_com_v5(frase)
        if hit:
            raise RoutineError(f"o gatilho \"{raw}\" contém \"{hit}\", que a interface da v5 já usa para outro comando")
        if len(frase) > 80:
            raise RoutineError("gatilho muito longo (máx. 80 caracteres)")
        if frase not in out:
            out.append(frase)
    return out


def _open_url(url: str) -> str:
    return "aberto" if webbrowser.open(url, new=2) else "nao foi possivel abrir o navegador"


def _open_app(app: str) -> str:
    from actions.open_app import open_app
    return open_app({"app_name": app})


def _run_step(step: dict, depth: int, spoken: list[str]) -> str:
    t = step["type"]
    if t in ("open_url", "play"):
        return _open_url(step["url"])
    if t == "open_app":
        return _open_app(step["app"])
    if t == "timer":
        tm = store.timer_start(step["minutes"] * 60, step["label"])
        return f"timer {tm['label']} iniciado"
    if t == "notify":
        notify("Rotina", step["text"], speak=False)
        return "notificado"
    if t == "say":
        spoken.append(step["text"])
        return "dito"
    if t == "wait":
        time.sleep(step["seconds"])
        return "ok"
    if t == "command":
        from features.commands import entregar, interceptar
        r = interceptar(step["text"])
        if r is None:
            return "comando nao reconhecido"
        entregar(r)
        spoken.append(r.texto)
        return r.texto
    if t == "routine":
        inner = store.routine_find(step["name"])
        if not inner:
            return f"rotina {step['name']!r} nao existe"
        if depth >= MAX_DEPTH:
            return "profundidade maxima de rotinas atingida"
        res = run(inner, depth + 1)
        spoken.extend(s for s in [res.get("speech")] if s)
        return f"rotina {inner['name']} executada"
    return "tipo desconhecido"


def run(routine: dict, depth: int = 0) -> dict:
    """Executa os passos em ordem. Falha de um passo nao interrompe os outros."""
    results: list[dict] = []
    spoken: list[str] = []
    for st in routine.get("steps", []):
        try:
            out = _run_step(st, depth, spoken)
            results.append({"step": st, "ok": True, "result": out})
        except Exception as exc:
            log.warning("[ROTINA] %s: passo %s falhou: %s", routine.get("name"), st.get("type"), exc)
            results.append({"step": st, "ok": False, "result": str(exc)})
    if routine.get("id"):
        store.routine_touch(routine["id"])
    ok = sum(r["ok"] for r in results)
    speech = " ".join(spoken) or f"Rotina {routine.get('name')} executada, senhor."
    log.info("[ROTINA] %s: %d/%d passos ok", routine.get("name"), ok, len(results))
    return {"routine": routine.get("name"), "results": results, "ok": ok,
            "total": len(results), "speech": speech}


def _sem_nome(t: str) -> str:
    """Rotina salva com "bom dia jarvis" continua valendo para "bom dia friday"."""
    return re.sub(r"\bjarvis\b", "friday", t)


def match_trigger(frase: str) -> dict | None:
    """Rotina cujo gatilho e exatamente a frase (ja normalizada)."""
    for r in store.routine_list():
        if _sem_nome(frase) in map(_sem_nome, r["triggers"]):
            return r
    return None
