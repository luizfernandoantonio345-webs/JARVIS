"""
Gravacao de tela com ffmpeg (um processo por vez, controlado do inicio ao fim).

Parar e gracioso: manda 'q' pelo stdin (o ffmpeg fecha o arquivo direito),
espera; se nao sair, terminate(); por ultimo kill(). O processo nunca fica
orfao: o shutdown do app tambem para a gravacao.

Pasta: JARVIS_RECORDINGS_DIR (padrao ~/Videos/JARVIS).
Captura por SO:
    Linux   x11grab no $DISPLAY (Wayland puro nao e suportado pelo ffmpeg)
    Windows gdigrab desktop
    macOS   avfoundation (tela 1)
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("jarvis.productivity.recorder")

_lock = threading.RLock()  # stop() chama status() com o lock na mao
_proc: subprocess.Popen | None = None
_file: Path | None = None
_started: float | None = None


def output_dir() -> Path:
    raw = os.getenv("JARVIS_RECORDINGS_DIR", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / "Videos" / "Sexta-Feira"


def ffmpeg_path() -> str | None:
    return shutil.which(os.getenv("JARVIS_FFMPEG", "ffmpeg"))


def _input_args() -> list[str]:
    system = platform.system()
    if system == "Windows":
        return ["-f", "gdigrab", "-framerate", "30", "-i", "desktop"]
    if system == "Darwin":
        return ["-f", "avfoundation", "-framerate", "30", "-i", "1:none"]
    display = os.getenv("DISPLAY")
    if not display:
        raise RuntimeError("sem $DISPLAY (gravacao no Linux exige sessao X11/XWayland)")
    return ["-f", "x11grab", "-framerate", "30", "-i", display]


def status() -> dict:
    with _lock:
        running = _proc is not None and _proc.poll() is None
        return {
            "recording": running,
            "file": str(_file) if _file else None,
            "elapsed": round(time.time() - _started, 1) if running and _started else 0,
            "folder": str(output_dir()),
            "ffmpeg": bool(ffmpeg_path()),
        }


def start() -> dict:
    global _proc, _file, _started
    with _lock:
        if _proc is not None and _proc.poll() is None:
            raise RuntimeError("ja existe uma gravacao em andamento")
        exe = ffmpeg_path()
        if not exe:
            raise RuntimeError("ffmpeg nao encontrado no PATH (instale o ffmpeg ou defina JARVIS_FFMPEG)")
        folder = output_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"gravacao_{datetime.now():%Y%m%d_%H%M%S}.mp4"
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-y", *_input_args(),
               "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)]
        _proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _file, _started = path, time.time()
    time.sleep(0.6)  # erro de captura aparece rapido (display, permissao)
    with _lock:
        if _proc is not None and _proc.poll() is not None:
            err = (_proc.stderr.read() if _proc.stderr else b"").decode(errors="replace")[-400:]
            _proc = None
            raise RuntimeError(f"ffmpeg encerrou ao iniciar: {err.strip() or 'sem detalhes'}")
    log.info("[REC] gravando em %s", path)
    return status()


def stop(timeout: float = 10.0) -> dict:
    global _proc, _started
    with _lock:
        proc, path = _proc, _file
        if proc is None or proc.poll() is not None:
            _proc = None
            return {**status(), "stopped": False}
        try:
            if proc.stdin:
                proc.stdin.write(b"q")
                proc.stdin.flush()
                proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        _proc, _started = None, None
    size = path.stat().st_size if path and path.exists() else 0
    log.info("[REC] gravacao encerrada: %s (%d bytes)", path, size)
    return {**status(), "stopped": True, "file": str(path) if path else None, "size": size}


def list_recordings(limit: int = 30) -> list[dict]:
    folder = output_dir()
    if not folder.is_dir():
        return []
    files = sorted(folder.glob("gravacao_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime} for p in files[:limit]]
