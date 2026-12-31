"""
Notificacoes: nativa do sistema operacional + aviso na interface (/ws/v6).

O texto nunca e interpolado em codigo executavel (licao do B4, lembretes da
v5 com injecao de comando):
    Linux   notify-send com lista de argumentos
    macOS   osascript com 'on run argv' (texto vai como argumento)
    Windows PowerShell le o texto de variavel de ambiente, nao do script
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess

log = logging.getLogger("jarvis.productivity.notify")

_PS_SCRIPT = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$n = New-Object System.Windows.Forms.NotifyIcon;"
    "$n.Icon = [System.Drawing.SystemIcons]::Information;"
    "$n.Visible = $true;"
    "$n.ShowBalloonTip(10000, $env:JARVIS_NOTIFY_TITLE, $env:JARVIS_NOTIFY_BODY, 'Info');"
    "Start-Sleep -Seconds 10; $n.Dispose()"
)


def native(title: str, body: str) -> bool:
    """Notificacao do SO. Nunca levanta excecao; False se nao deu."""
    title = (title or "Sexta-Feira")[:120]
    body = (body or "")[:500]
    system = platform.system()
    try:
        if system == "Linux":
            exe = shutil.which("notify-send")
            if not exe:
                return False
            subprocess.Popen([exe, "--app-name=Sexta-Feira", title, body],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if system == "Darwin":
            subprocess.Popen(["osascript", "-e", "on run argv",
                              "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                              "-e", "end run", title, body],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if system == "Windows":
            env = {**os.environ, "JARVIS_NOTIFY_TITLE": title, "JARVIS_NOTIFY_BODY": body}
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", _PS_SCRIPT],
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
    except Exception as exc:
        log.info("[NOTIFY] nativa falhou: %s", exc)
    return False


def notify(title: str, body: str, *, speak: bool = True, level: str = "info",
           extra: dict | None = None) -> None:
    """Avisa no SO e na interface (toast, notificacao do navegador e voz)."""
    native(title, body)
    if speak and title in ("Lembrete", "Timer", "Pomodoro"):
        try:
            from extras import tom
            tom.sempre_falar(body)               # fala ate no modo silencioso
        except Exception as exc:
            log.debug("[NOTIFY] tom: %s", exc)
    try:
        from features.hub import hub
        hub.publish_threadsafe("ui", "notify", {
            "toast": f"{title}: {body}" if body else title,
            "notify": body or title, "level": level,
            "speak": body if speak else None, **(extra or {}),
        })
    except Exception as exc:
        log.debug("[NOTIFY] interface indisponivel: %s", exc)
