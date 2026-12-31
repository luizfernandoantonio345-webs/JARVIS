"""Uma foto da tela, na memoria. O arquivo que o sistema cria e apagado antes da leitura.

No GNOME com Wayland so o portal (com a permissao do dono) e o gnome-screenshot
funcionam; grim, spectacle, scrot e import cobrem os outros ambientes.
"""
from __future__ import annotations

import io
import logging
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

log = logging.getLogger("jarvis.extras.ver_tela")

PORTAL_S = 50                # na primeira vez o GNOME pergunta na tela, e o dono precisa clicar
COMANDO_S = 15
MAX_BYTES = 80_000_000


class SemCaptura(Exception):
    """Nao deu para olhar a tela; a mensagem ja vai pronta para o Senhor."""


# A resposta do portal volta como sinal SO para a conexao que pediu: `gdbus call`
# desliga antes de receber. Por isso um script curto no Python do sistema, que no
# Ubuntu ja traz o gi (o da .venv nao tem).
_PORTAL = r'''
import os, sys
try:
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    ficha = "friday" + os.urandom(6).hex()
    pedido = "/org/freedesktop/portal/desktop/request/%s/%s" % (bus.get_unique_name()[1:].replace(".", "_"), ficha)
    laco, saida = GLib.MainLoop(), [12]
    def chegou(_b, _s, _p, _i, _n, dados):
        codigo, res = dados.unpack()
        saida[0] = 11 if codigo else 0 if res.get("uri") else 13
        if not saida[0]:
            print(res["uri"])
        laco.quit()
    bus.signal_subscribe("org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
                         pedido, None, Gio.DBusSignalFlags.NONE, chegou)
    bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Screenshot",
                  "Screenshot", GLib.Variant("(sa{sv})", ("", {"handle_token": GLib.Variant("s", ficha),
                                                               "interactive": GLib.Variant("b", False)})),
                  None, Gio.DBusCallFlags.NONE, 10000, None)
    GLib.timeout_add_seconds(int(sys.argv[1]), laco.quit)
    laco.run()
except Exception:
    sys.exit(13)
sys.exit(saida[0])
'''
_RECUSOU, _SEM_RESPOSTA = 11, 12

_LIBERAR = ("gdbus call --session --dest org.freedesktop.impl.portal.PermissionStore --object-path "
            "/org/freedesktop/impl/portal/PermissionStore --method "
            "org.freedesktop.impl.portal.PermissionStore.DeletePermission screenshot screenshot \"''\"")

_DA_SESSAO = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS")


def _ambiente() -> dict[str, str]:
    """O ambiente da sessao grafica. O servico pode ter subido antes dela, sem as variaveis."""
    env = dict(os.environ)
    if shutil.which("systemctl"):
        try:
            r = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, timeout=3)
            for linha in r.stdout.decode("utf-8", "replace").splitlines():
                k, _, v = linha.partition("=")
                if k in _DA_SESSAO and v and not v.startswith("$'"):
                    env.setdefault(k, v)
        except (OSError, subprocess.SubprocessError):
            pass
    return env


def _presta(img: bytes) -> bool:
    """Captura barrada no Wayland volta como imagem toda preta, sem erro nenhum."""
    try:
        from PIL import Image
    except ImportError:
        return bool(img)
    try:
        with Image.open(io.BytesIO(img)) as im:
            menor, maior = im.convert("L").getextrema()
        return maior - menor > 8
    except Exception:
        return False


def _ler_e_apagar(arq: Path) -> bytes:
    try:
        return arq.read_bytes() if arq.stat().st_size <= MAX_BYTES else b""
    except OSError:
        return b""
    finally:
        try:
            arq.unlink(missing_ok=True)
        except OSError:
            log.warning("[TELA] a captura temporaria nao pode ser apagada")


def _python_do_sistema() -> str | None:
    return next((p for p in ("/usr/bin/python3", "/bin/python3") if os.path.exists(p)), None)


def _pelo_portal(env: dict[str, str]) -> bytes | None:
    """None = o portal nao existe aqui. Recusa e SemCaptura: nao se procura outro
    programa para contornar o "nao" do dono."""
    py = _python_do_sistema()
    if not py:
        return None
    try:
        r = subprocess.run([py, "-I", "-c", _PORTAL, str(PORTAL_S)], capture_output=True, timeout=PORTAL_S + 15, env=env)
    except subprocess.TimeoutExpired:
        raise SemCaptura("O sistema não respondeu ao pedido de ver a tela, senhor. Tente de novo.") from None
    except OSError:
        return None
    if r.returncode == _RECUSOU:
        raise SemCaptura("O sistema não me deixou ver a tela, senhor: a permissão foi negada. "
                         f"Para eu poder pedir de novo, rode no terminal:\n`{_LIBERAR}`")
    if r.returncode == _SEM_RESPOSTA:
        raise SemCaptura("Pedi para ver a tela e ninguém respondeu à janela de permissão no PC. Permita lá e peça de novo, senhor.")
    uri = urlparse(r.stdout.decode("utf-8", "replace").strip())
    if r.returncode or uri.scheme != "file":
        return None
    return _ler_e_apagar(Path(url2pathname(uri.path)))


def _programas(env: dict[str, str]) -> list[list[str]]:
    wayland = bool(env.get("WAYLAND_DISPLAY"))
    lista = [["gnome-screenshot", "-f"]]
    lista += [["grim"]] if wayland else []
    lista += [["spectacle", "-b", "-n", "-f", "-o"]]
    # no Wayland estes dois so enxergam as janelas do XWayland, com o resto preto
    lista += [["scrot"], ["import", "-window", "root"]] if not wayland else []
    return [c for c in lista if shutil.which(c[0])]


def _por_programa(cmd: list[str], env: dict[str, str]) -> bytes:
    memoria = env.get("XDG_RUNTIME_DIR") or ""               # tmpfs: a imagem nem chega ao disco
    with tempfile.TemporaryDirectory(prefix="friday-", dir=memoria if os.path.isdir(memoria) else None) as d:
        arq = Path(d) / "tela.png"
        try:
            # umask 077: o arquivo ja nasce 0600
            subprocess.run([*cmd, str(arq)], capture_output=True, timeout=COMANDO_S, env=env, umask=0o077)
        except (OSError, subprocess.SubprocessError) as e:
            log.info("[TELA] %s falhou: %s", cmd[0], type(e).__name__)
        return _ler_e_apagar(arq)


def capturar() -> bytes:
    """A tela agora (PNG). Levanta SemCaptura com o motivo."""
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        raise SemCaptura("Estou rodando sem acesso à área de trabalho, senhor; não consigo olhar a tela daqui.")
    if platform.system() != "Linux":
        raise SemCaptura("Por enquanto só sei olhar a tela no Linux, senhor. Copie o texto do erro e diga: que erro é esse que eu copiei?")
    env = _ambiente()
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        raise SemCaptura("Não achei uma sessão gráfica aberta neste PC, senhor. Entre na área de trabalho e, se continuar, "
                         "reinicie meu serviço: `systemctl --user restart jarvis`")
    img = _pelo_portal(env)
    if img and _presta(img):
        return img
    programas = _programas(env)
    for cmd in programas:
        img = _por_programa(cmd, env)
        if img and _presta(img):
            return img
    if programas:
        raise SemCaptura("Tentei capturar a tela, senhor, mas a imagem não veio. Copie o texto e diga: que erro é esse que eu copiei?")
    raise SemCaptura("Falta um programa para capturar a tela, senhor. Rode no terminal: `sudo apt install gnome-screenshot`")
