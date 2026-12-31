"""
Processos: listar e encerrar com dry-run.

preview(pid) mostra exatamente o que seria encerrado e devolve um token
ligado ao pid E ao horario de criacao do processo; terminate(pid, token) so
age se o token bater (um pid reciclado por outro programa nao e atingido).

Nunca encerra processo do sistema: pid 0/1/4, de outro usuario (root, SYSTEM,
servicos), da lista de processos essenciais de cada SO, a propria Sexta-Feira e
seus processos pais.
"""
from __future__ import annotations

import getpass
import hashlib
import hmac
import os
import secrets
import sys

import psutil

from features import actionlog

_SECRET = secrets.token_bytes(32)

ESSENCIAIS = {
    # Windows
    "system", "system idle process", "registry", "memory compression", "secure system", "smss.exe",
    "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe", "spoolsv.exe",
    "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe", "securityhealthsystray.exe", "audiodg.exe",
    "taskhostw.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "searchhost.exe",
    "runtimebroker.exe", "textinputhost.exe", "conhost.exe", "wudfhost.exe", "dllhost.exe",
    # Linux / macOS
    "systemd", "init", "kthreadd", "launchd", "kernel_task", "windowserver", "loginwindow", "xorg", "xwayland",
    "gnome-shell", "gnome-session-binary", "plasmashell", "kwin_x11", "kwin_wayland", "mutter", "xfwm4",
    "pipewire", "pipewire-pulse", "wireplumber", "pulseaudio", "dbus-daemon", "dbus-broker", "sshd",
    "login", "gdm", "gdm3", "sddm", "lightdm", "networkmanager", "polkitd", "udisksd", "upowerd",
    "systemd-logind", "systemd-journald", "systemd-udevd", "gsd-xsettings", "at-spi-bus-launcher",
    "ibus-daemon", "gnome-keyring-daemon", "xdg-desktop-portal", "xdg-document-portal", "xdg-permission-store",
}
_SYSTEM_USERS = {"root", "system", "nt authority\\system", "nt authority\\local service",
                 "nt authority\\network service", "local service", "network service"}


def _me() -> str:
    try:
        return getpass.getuser().lower()
    except Exception:
        return ""


def _same_user(username: str | None) -> bool:
    if not username:
        return False
    u = username.lower()
    me = _me()
    return u == me or u.endswith("\\" + me)


def _own_lineage() -> set[int]:
    pids = {os.getpid()}
    try:
        for p in psutil.Process().parents():
            pids.add(p.pid)
    except psutil.Error:
        pass
    return pids


def protection(p: psutil.Process) -> str | None:
    """Motivo para NAO encerrar, ou None se pode."""
    try:
        name = (p.name() or "").lower()
        user = p.username()
    except psutil.AccessDenied:
        return "sem permissao para ler o processo"
    if p.pid in (0, 1, 4):
        return "processo do sistema"
    if name in ESSENCIAIS:
        return "processo essencial do sistema"
    if (user or "").lower() in _SYSTEM_USERS:
        return "processo do sistema"
    if not _same_user(user):
        return f"pertence a outro usuario ({user})"
    if p.pid in _own_lineage():
        return "e a propria Sexta-Feira (ou o terminal que o iniciou)"
    return None


def _token(pid: int, create_time: float) -> str:
    return hmac.new(_SECRET, f"{pid}:{create_time}".encode(), hashlib.sha256).hexdigest()[:32]


def preview(pid: int) -> dict:
    """Dry-run: o que seria encerrado. Nao muda nada."""
    p = psutil.Process(pid)
    with p.oneshot():
        info = {"pid": pid, "name": p.name(), "create_time": p.create_time()}
        for key, fn in (("exe", p.exe), ("user", p.username), ("status", p.status)):
            try:
                info[key] = fn()
            except psutil.Error:
                info[key] = None
        try:
            info["cmdline"] = " ".join(p.cmdline())[:400]
        except psutil.Error:
            info["cmdline"] = None
        try:
            info["rss"] = p.memory_info().rss
        except psutil.Error:
            info["rss"] = None
        try:
            info["children"] = len(p.children(recursive=True))
        except psutil.Error:
            info["children"] = 0
    reason = protection(p)
    info.update({"dry_run": True, "protected": reason is not None, "reason": reason,
                 "token": None if reason else _token(pid, info["create_time"]),
                 "will": None if reason else
                 f"Encerrar {info['name']} (pid {pid}) de forma educada (SIGTERM / fechar); "
                 f"se nao fechar em 5 s e 'forcar' estiver marcado, matar."})
    actionlog.record("pc", "process.preview", {"pid": pid, "name": info["name"], "protected": reason},
                     dry_run=True)
    return info


class ProcessError(ValueError):
    pass


def terminate(pid: int, token: str, force: bool = False) -> dict:
    try:
        p = psutil.Process(pid)
        ct = p.create_time()
    except psutil.NoSuchProcess as exc:
        raise ProcessError("o processo ja terminou") from exc
    if not hmac.compare_digest(token or "", _token(pid, ct)):
        raise ProcessError("confirmacao invalida: rode a simulacao de novo")
    reason = protection(p)
    if reason:
        raise ProcessError(f"protegido: {reason}")
    name = p.name()
    try:
        p.terminate()
        p.wait(timeout=5)
        how = "encerrado"
    except psutil.TimeoutExpired:
        if not force:
            actionlog.record("pc", "process.terminate", {"pid": pid, "name": name, "result": "nao fechou"},
                             dry_run=False, ok=False)
            return {"pid": pid, "name": name, "ok": False, "result": "nao fechou em 5 s (marque forcar)"}
        p.kill()
        p.wait(timeout=3)
        how = "forcado"
    except psutil.NoSuchProcess:
        how = "encerrado"
    except psutil.AccessDenied as exc:
        actionlog.record("pc", "process.terminate", {"pid": pid, "name": name, "result": "acesso negado"},
                         dry_run=False, ok=False)
        raise ProcessError("acesso negado pelo sistema") from exc
    actionlog.record("pc", "process.terminate", {"pid": pid, "name": name, "result": how}, dry_run=False)
    return {"pid": pid, "name": name, "ok": True, "result": how}


def platform_name() -> str:
    return "windows" if sys.platform == "win32" else ("macos" if sys.platform == "darwin" else "linux")
