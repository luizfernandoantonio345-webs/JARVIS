"""
Historico da area de transferencia ("Copiados").

Polling leve (1,5 s) do texto copiado, guardado em data/v6.db com limite de
500 itens. Pode ser pausado. Conteudo que pareca segredo (senha, token,
chave privada) nunca e gravado.

Leitura sem dependencia nova:
    Linux   xclip / xsel / wl-paste (o que existir)
    macOS   pbpaste
    Windows API Win32 via ctypes (sem abrir PowerShell a cada 1,5 s)
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import platform
import re
import shutil
import subprocess
from collections import Counter

from . import store

log = logging.getLogger("jarvis.productivity.clipboard")

POLL_S = 1.5
MAX_CHARS = 20_000

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                        # AWS access key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),              # GitHub
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),                  # OpenAI/Anthropic-like
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b"),          # Slack
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),                  # Google API
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),  # JWT
    re.compile(r"(?i)\b(?:password|senha|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+"),
]


def _entropy(s: str) -> float:
    counts = Counter(s)
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def looks_secret(text: str) -> bool:
    """Heuristica conservadora: na duvida, nao guarda."""
    t = text.strip()
    if not t:
        return False
    if any(p.search(t) for p in _SECRET_PATTERNS):
        return True
    if " " in t or "\n" in t or len(t) < 8 or len(t) > 200:
        return False
    if t.startswith(("http://", "https://", "www.", "/", "~/", "C:\\")):
        return False
    lower, upper = bool(re.search(r"[a-z]", t)), bool(re.search(r"[A-Z]", t))
    digit = bool(re.search(r"\d", t))
    if len(t) <= 64 and not re.fullmatch(r"[\w.\-+]+@[\w.\-]+", t):
        # senha tipica: maiuscula + minuscula + digito, sem ponto nem barra.
        # Nomes de arquivo, versoes e valores (Report_2024.pdf, v1.2.3,
        # R$150,00) tem ponto/barra ou falta uma classe, e passam.
        if lower and upper and digit and not re.search(r"[./\\]", t):
            return True
    # token tipico: longo, sem espaco, alta entropia
    if len(t) >= 24 and _entropy(t) > 4.0:
        return True
    return False


# ── leitura do clipboard ──────────────────────────────────────────────────────
def _read_windows() -> str | None:
    import ctypes
    from ctypes import wintypes

    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _linux_cmd() -> list[str] | None:
    for cmd in (["wl-paste", "--no-newline", "--type", "text"],
                ["xclip", "-selection", "clipboard", "-o"],
                ["xsel", "--clipboard", "--output"]):
        if shutil.which(cmd[0]):
            return cmd
    return None


def read_clipboard() -> str | None:
    system = platform.system()
    try:
        if system == "Windows":
            return _read_windows()
        cmd = ["pbpaste"] if system == "Darwin" else _linux_cmd()
        if not cmd:
            return None
        r = subprocess.run(cmd, capture_output=True, timeout=2)
        if r.returncode != 0:
            return None
        return r.stdout.decode("utf-8", errors="replace")
    except Exception:
        return None


def backend_available() -> bool:
    system = platform.system()
    return system in ("Windows", "Darwin") or _linux_cmd() is not None


# ── coleta ───────────────────────────────────────────────────────────────────
def is_paused() -> bool:
    return bool(store.get_setting("clipboard_paused", False))


def set_paused(paused: bool) -> None:
    store.set_setting("clipboard_paused", bool(paused))


def capture(text: str | None) -> dict | None:
    """Guarda o texto se for novo, nao vazio e nao parecer segredo."""
    if not text or not text.strip() or len(text) > MAX_CHARS:
        return None
    if looks_secret(text):
        return None
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    return store.clip_add(text, digest)


_task: asyncio.Task | None = None


async def _loop() -> None:
    last = None
    was_paused = False
    while True:
        try:
            if is_paused():
                was_paused = True
            else:
                text = await asyncio.to_thread(read_clipboard)
                if was_paused:
                    # o que foi copiado durante a pausa nao entra no historico
                    last, was_paused = text, False
                elif text is not None and text != last:
                    last = text
                    if await asyncio.to_thread(capture, text):
                        from features.hub import hub
                        await hub.publish("ui", "clipboard.new", None)
        except Exception as exc:
            log.debug("[CLIP] leitura falhou: %s", exc)
        await asyncio.sleep(POLL_S)


def start() -> None:
    global _task
    if _task is None and backend_available():
        _task = asyncio.get_running_loop().create_task(_loop())
        log.info("[CLIP] historico da area de transferencia ativo")
    elif not backend_available():
        log.info("[CLIP] nenhum leitor de clipboard (instale xclip, xsel ou wl-clipboard)")


async def stop() -> None:
    global _task
    if _task:
        _task.cancel()
        _task = None
