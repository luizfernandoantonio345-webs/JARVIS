"""
Programas que abrem com o sistema: listar e ativar/desativar com dry-run.

Desativar usa o mecanismo nativo e reversivel de cada SO (nada e apagado):
- Linux (XDG autostart): Hidden=true no arquivo do usuario em
  ~/.config/autostart. Entrada do sistema (/etc/xdg/autostart) ganha uma
  copia do usuario que a sobrepoe, marcada X-JARVIS-Override; reativar apaga
  so essa copia.
- Windows: a chave StartupApproved do Explorer, a mesma que o Gerenciador de
  Tarefas usa. Entradas da maquina (HKLM, pasta de todos os usuarios) exigem
  administrador e aparecem so para leitura.
- macOS: so listagem (LaunchAgents do usuario).

Componentes da sessao (chaveiro, som, configuracoes do desktop, Defender...)
aparecem como protegidos e nao podem ser desativados aqui.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import struct
import sys
import time
from pathlib import Path
from typing import Any

from features import actionlog

_SECRET = secrets.token_bytes(32)

_PROTECTED = re.compile(
    r"(gnome-keyring|org\.gnome\.settingsdaemon|gsd-|at-spi|polkit|pulseaudio|pipewire|wireplumber|"
    r"xdg-user-dirs|user-dirs-update|ibus|im-launch|spice-vdagent|snap-userd|org\.freedesktop|"
    r"gnome-shell|xfce4-|xfsettingsd|org\.kde\.|plasma|kwalletd|geoclue|tracker-|"
    r"securityhealth|windowsdefender|windows defender|ctfmon)", re.I)


class StartupError(ValueError):
    pass


def _token(entry_id: str, enabled: bool) -> str:
    return hmac.new(_SECRET, f"{entry_id}:{enabled}".encode(), hashlib.sha256).hexdigest()[:32]


# ── Linux (XDG) ──────────────────────────────────────────────────────────────
def _xdg_user_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart"


def _xdg_system_dirs() -> list[Path]:
    dirs = os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg"
    return [Path(d) / "autostart" for d in dirs.split(":") if d]


def _parse_desktop(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    in_entry = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            in_entry = s == "[Desktop Entry]"
            continue
        if in_entry and "=" in s and not s.startswith("#"):
            k, v = s.split("=", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def _set_keys(text: str, values: dict[str, str]) -> str:
    """Troca/insere chaves no grupo [Desktop Entry], preservando o resto."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "[Desktop Entry]"), None)
    if start is None:
        lines = ["[Desktop Entry]"] + lines
        start = 0
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    pending = dict(values)
    for i in range(start + 1, end):
        k = lines[i].split("=", 1)[0].strip()
        if k in pending:
            lines[i] = f"{k}={pending.pop(k)}"
    lines[end:end] = [f"{k}={v}" for k, v in pending.items()]
    return "\n".join(lines) + "\n"


def _xdg_enabled(d: dict[str, str]) -> bool:
    return d.get("Hidden", "false").lower() != "true" and \
        d.get("X-GNOME-Autostart-enabled", "true").lower() != "false"


def _xdg_here(d: dict[str, str]) -> bool:
    desk = {x.lower() for x in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") if x}
    only = {x.lower() for x in d.get("OnlyShowIn", "").split(";") if x}
    nots = {x.lower() for x in d.get("NotShowIn", "").split(";") if x}
    if only and desk and not (only & desk):
        return False
    return not (nots and desk & nots)


def _list_xdg() -> list[dict[str, Any]]:
    files: dict[str, tuple[Path | None, Path | None]] = {}
    for sysdir in reversed(_xdg_system_dirs()):
        if sysdir.is_dir():
            for f in sysdir.glob("*.desktop"):
                files[f.name] = (f, None)
    udir = _xdg_user_dir()
    if udir.is_dir():
        for f in udir.glob("*.desktop"):
            files[f.name] = (files.get(f.name, (None, None))[0], f)
    out = []
    for name, (sysf, userf) in sorted(files.items()):
        eff = userf or sysf
        assert eff is not None
        try:
            d = _parse_desktop(eff.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        sysd = _parse_desktop(sysf.read_text(encoding="utf-8", errors="replace")) if sysf else {}
        session_part = sysd.get("X-GNOME-AutoRestart", "").lower() == "true" or \
            bool(sysd.get("X-GNOME-Autostart-Phase"))
        protected = None
        if _PROTECTED.search(name) or (sysf and session_part):
            protected = "componente da sessao do desktop"
        entry_id = f"xdg:{name}"
        enabled = _xdg_enabled(d)
        out.append({
            "id": entry_id, "name": d.get("Name") or name, "command": d.get("Exec", ""),
            "source": "usuario" if userf and not sysf else ("sistema (sobreposto)" if userf else "sistema"),
            "path": str(eff), "enabled": enabled, "active_here": _xdg_here(d),
            "manageable": protected is None, "protected": protected,
        })
    return out


def _apply_xdg(name: str, enable: bool) -> str:
    udir = _xdg_user_dir()
    userf = udir / name
    sysf = next((d / name for d in _xdg_system_dirs() if (d / name).is_file()), None)
    if enable:
        if userf.is_file():
            d = _parse_desktop(userf.read_text(encoding="utf-8", errors="replace"))
            if d.get("X-JARVIS-Override") == "true" and sysf:
                userf.unlink()
                return f"removida a sobreposicao {userf}"
            userf.write_text(_set_keys(userf.read_text(encoding="utf-8", errors="replace"),
                                       {"Hidden": "false", "X-GNOME-Autostart-enabled": "true"}), encoding="utf-8")
            return f"Hidden=false em {userf}"
        return "ja estava ativo"
    udir.mkdir(parents=True, exist_ok=True)
    if userf.is_file():
        userf.write_text(_set_keys(userf.read_text(encoding="utf-8", errors="replace"), {"Hidden": "true"}),
                         encoding="utf-8")
        return f"Hidden=true em {userf}"
    if not sysf:
        raise StartupError("entrada nao encontrada")
    userf.write_text(_set_keys(sysf.read_text(encoding="utf-8", errors="replace"),
                               {"Hidden": "true", "X-JARVIS-Override": "true"}), encoding="utf-8")
    return f"criada sobreposicao {userf} com Hidden=true"


# ── Windows (Run + pasta Inicializar, aprovados via StartupApproved) ─────────
_winreg: Any = None
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _reg():
    global _winreg
    if _winreg is None:
        import winreg  # type: ignore[import-not-found]
        _winreg = winreg
    return _winreg


def _reg_values(root, path: str) -> list[tuple[str, Any]]:
    w = _reg()
    try:
        key = w.OpenKey(root, path, 0, w.KEY_READ)
    except OSError:
        return []
    out, i = [], 0
    try:
        while True:
            try:
                name, data, _t = w.EnumValue(key, i)
            except OSError:
                break
            out.append((name, data))
            i += 1
    finally:
        w.CloseKey(key)
    return out


def _approved(root, sub: str, name: str) -> bool:
    w = _reg()
    try:
        key = w.OpenKey(root, f"{_APPROVED}\\{sub}", 0, w.KEY_READ)
        try:
            data, _t = w.QueryValueEx(key, name)
        finally:
            w.CloseKey(key)
    except OSError:
        return True  # sem registro de aprovacao = ativo
    return not (bytes(data)[:1] and bytes(data)[0] & 1)


def _startup_folders() -> list[tuple[str, Path, bool]]:
    out = []
    if os.environ.get("APPDATA"):
        out.append(("pasta", Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup", True))
    if os.environ.get("PROGRAMDATA"):
        out.append(("pasta-todos", Path(os.environ["PROGRAMDATA"]) / "Microsoft/Windows/Start Menu/Programs/StartUp",
                    False))
    return out


def _list_windows() -> list[dict[str, Any]]:
    w = _reg()
    hkcu, hklm = w.HKEY_CURRENT_USER, w.HKEY_LOCAL_MACHINE
    out: list[dict[str, Any]] = []

    def add(src: str, name: str, cmd: str, enabled: bool, manageable: bool, path: str) -> None:
        prot = "componente do Windows" if _PROTECTED.search(name) else None
        out.append({"id": f"win:{src}:{name}", "name": name, "command": cmd, "source": src, "path": path,
                    "enabled": enabled, "active_here": True, "manageable": manageable and prot is None,
                    "protected": prot or (None if manageable else "da maquina (exige administrador)")})

    for name, cmd in _reg_values(hkcu, _RUN):
        add("hkcu", name, str(cmd), _approved(hkcu, "Run", name), True, f"HKCU\\{_RUN}")
    for name, cmd in _reg_values(hklm, _RUN):
        add("hklm", name, str(cmd), _approved(hklm, "Run", name), False, f"HKLM\\{_RUN}")
    for name, cmd in _reg_values(hklm, _RUN32):
        add("hklm32", name, str(cmd), _approved(hklm, "Run32", name), False, f"HKLM\\{_RUN32}")
    for src, folder, manageable in _startup_folders():
        if folder.is_dir():
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.name.lower() != "desktop.ini":
                    root = hkcu if manageable else hklm
                    add(src, f.name, str(f), _approved(root, "StartupFolder", f.name), manageable, str(folder))
    return out


def _apply_windows(src: str, name: str, enable: bool) -> str:
    w = _reg()
    sub = {"hkcu": "Run", "pasta": "StartupFolder"}.get(src)
    if sub is None:
        raise StartupError("entrada da maquina: exige administrador")
    # 12 bytes: flag (02 ativo / 03 desativado) + FILETIME de quando mudou
    filetime = int((time.time() + 11644473600) * 10_000_000)
    data = struct.pack("<IQ", 2 if enable else 3, 0 if enable else filetime)
    key = w.CreateKeyEx(w.HKEY_CURRENT_USER, f"{_APPROVED}\\{sub}", 0, w.KEY_SET_VALUE)
    try:
        w.SetValueEx(key, name, 0, w.REG_BINARY, data)
    finally:
        w.CloseKey(key)
    return f"StartupApproved\\{sub}\\{name} = {'ativo' if enable else 'desativado'}"


# ── macOS (so leitura) ───────────────────────────────────────────────────────
def _list_macos() -> list[dict[str, Any]]:
    out = []
    folder = Path.home() / "Library" / "LaunchAgents"
    if folder.is_dir():
        for f in sorted(folder.glob("*.plist")):
            out.append({"id": f"mac:{f.name}", "name": f.stem, "command": "", "source": "LaunchAgents",
                        "path": str(f), "enabled": True, "active_here": True, "manageable": False,
                        "protected": "no macOS, gerencie em Ajustes > Itens de Inicio"})
    return out


# ── API do modulo ────────────────────────────────────────────────────────────
def list_entries() -> list[dict[str, Any]]:
    if sys.platform == "win32":
        return _list_windows()
    if sys.platform == "darwin":
        return _list_macos()
    return _list_xdg()


def _find(entry_id: str) -> dict[str, Any]:
    e = next((x for x in list_entries() if x["id"] == entry_id), None)
    if e is None:
        raise StartupError("entrada nao encontrada")
    return e


def preview(entry_id: str, enable: bool) -> dict[str, Any]:
    """Dry-run: o que seria alterado. Nao muda nada."""
    e = _find(entry_id)
    if not e["manageable"]:
        will, token = None, None
    elif e["enabled"] == enable:
        will, token = "nada a fazer: ja esta assim", None
    else:
        how = ("Hidden=true no ~/.config/autostart" if entry_id.startswith("xdg:")
               else "StartupApproved do Windows (igual ao Gerenciador de Tarefas)")
        will = f"{'Ativar' if enable else 'Desativar'} {e['name']} na inicializacao via {how}. Reversivel."
        token = _token(entry_id, e["enabled"])
    actionlog.record("pc", "startup.preview", {"id": entry_id, "enable": enable}, dry_run=True)
    return {**e, "dry_run": True, "enable": enable, "will": will, "token": token}


def apply(entry_id: str, enable: bool, token: str) -> dict[str, Any]:
    e = _find(entry_id)
    if not e["manageable"]:
        raise StartupError(f"protegido: {e['protected']}")
    if not hmac.compare_digest(token or "", _token(entry_id, e["enabled"])):
        raise StartupError("confirmacao invalida ou o estado mudou: rode a simulacao de novo")
    if entry_id.startswith("xdg:"):
        done = _apply_xdg(entry_id[4:], enable)
    elif entry_id.startswith("win:"):
        _, src, name = entry_id.split(":", 2)
        done = _apply_windows(src, name, enable)
    else:
        raise StartupError("nao suportado neste sistema")
    actionlog.record("pc", "startup.apply", {"id": entry_id, "enable": enable, "done": done}, dry_run=False)
    return {"id": entry_id, "enabled": enable, "done": done}
