"""Tocar uma musica especifica no Spotify desktop.

1. Busca a faixa na Web API do Spotify com Client Credentials (so busca: nao
   pede login da conta). Chaves em JARVIS_SPOTIFY_CLIENT_ID / _SECRET, criadas
   gratis em https://developer.spotify.com/dashboard.
2. Abre o app (se fechado) e manda tocar pelo MPRIS (D-Bus):
   org.mpris.MediaPlayer2.Player.OpenUri("spotify:track:...").

Sem as chaves, `configurado()` e False e quem chama usa o YouTube.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
import time

log = logging.getLogger("jarvis.spotify")

_token: tuple[str, float] | None = None
_MPRIS = "org.mpris.MediaPlayer2.spotify"

# O Spotify em snap so aceita comandos de midia (MPRIS) de processos "nao
# confinados" pelo AppArmor. O JARVIS iniciado de dentro do VS Code herda o
# rotulo "vscode" e o Spotify recusa (AccessDenied). Iniciado de um terminal
# normal ou como servico do usuario, funciona.
_bloqueado_apparmor = False


def bloqueado_pelo_apparmor() -> bool:
    return _bloqueado_apparmor


def configurado() -> bool:
    return bool(os.getenv("JARVIS_SPOTIFY_CLIENT_ID") and os.getenv("JARVIS_SPOTIFY_CLIENT_SECRET"))


def instalado() -> bool:
    return bool(shutil.which("spotify")) or os.path.exists("/var/lib/snapd/desktop/applications/spotify_spotify.desktop")


def _obter_token() -> str | None:
    global _token
    if not configurado():
        return None  # sem as duas chaves nem tenta (antes: 400 no log a cada busca)
    if _token and _token[1] > time.time() + 30:
        return _token[0]
    import httpx
    cid, sec = os.getenv("JARVIS_SPOTIFY_CLIENT_ID", ""), os.getenv("JARVIS_SPOTIFY_CLIENT_SECRET", "")
    auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    try:
        r = httpx.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                       headers={"Authorization": f"Basic {auth}"}, timeout=6)
        r.raise_for_status()
        d = r.json()
        _token = (d["access_token"], time.time() + d.get("expires_in", 3600))
        return _token[0]
    except Exception as e:
        log.warning("[SPOTIFY] token falhou: %s", e)
        return None


def _norm(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t.lower())
    return re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def _parecido(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _escolher(consulta: str, itens: list[dict], tipo: str) -> dict:
    """Entre os 10 primeiros, combina a ORDEM do Spotify (que ja pesa
    popularidade; o campo popularity nao vem mais para apps em modo dev) com a
    parecenca com o que foi FALADO. So o 1o de uma busca com limit=1 errava:
    "sprinted" dava "Sprinted for the Sun" em vez de "Sprinter" (Dave)."""
    if tipo != "track" or len(itens) == 1:
        return itens[0]

    def nota(par) -> float:
        pos, i = par
        nome = i.get("name", "")
        artistas = " ".join(a["name"] for a in i.get("artists", []))
        sim = max(_parecido(consulta, nome), _parecido(consulta, f"{nome} {artistas}"),
                  _parecido(consulta, artistas))
        return 0.6 * (1 - pos / 10) + 0.4 * sim
    return max(enumerate(itens), key=nota)[1]


def _resumo(it: dict) -> dict:
    artista = " e ".join(a["name"] for a in it.get("artists", [])[:2]) or (it.get("owner") or {}).get("display_name", "")
    return {"uri": it["uri"], "nome": it["name"], "artista": artista}


def candidatos(consulta: str, tipo: str = "track") -> tuple[list[dict], dict | None]:
    """(top 10 da API resumidos, o escolhido). Usado pela busca e pela demonstracao."""
    tok = _obter_token()
    if not tok:
        return [], None
    import httpx
    try:
        r = httpx.get("https://api.spotify.com/v1/search",
                      params={"q": consulta, "type": tipo, "limit": 10, "market": "BR"},
                      headers={"Authorization": f"Bearer {tok}"}, timeout=6)
        r.raise_for_status()
        itens = [i for i in ((r.json().get(f"{tipo}s") or {}).get("items") or []) if i]
    except Exception as e:
        log.warning("[SPOTIFY] busca falhou: %s", e)
        return [], None
    if not itens:
        return [], None
    return [_resumo(i) for i in itens], _resumo(_escolher(consulta, itens, tipo))


def buscar(consulta: str, tipo: str = "track") -> dict | None:
    """Melhor resultado: {'uri', 'nome', 'artista'}. tipo: track | playlist | artist | album."""
    return candidatos(consulta, tipo)[1]


def tocando_agora() -> dict | None:
    """{'titulo', 'artista', 'status'} do Spotify via MPRIS (None se nao der)."""
    st = _gdbus("--dest", _MPRIS, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
    md = _gdbus("--dest", _MPRIS, "--object-path", "/org/mpris/MediaPlayer2", "--method",
                "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "Metadata")
    if not st or st.returncode != 0:
        return None
    titulo = re.search(r"'xesam:title': <'((?:[^'\\]|\\.)*)'>", md.stdout if md else "")
    artista = re.search(r"'xesam:artist': <\['((?:[^'\\]|\\.)*)'", md.stdout if md else "")
    status = re.search(r"'(Playing|Paused|Stopped)'", st.stdout)
    return {"titulo": titulo.group(1) if titulo else "", "artista": artista.group(1) if artista else "",
            "status": status.group(1) if status else "?"}


def pausar() -> bool:
    r = _gdbus("--dest", _MPRIS, "--object-path", "/org/mpris/MediaPlayer2", "--method",
               "org.mpris.MediaPlayer2.Player.Pause")
    return bool(r and r.returncode == 0)


def _gdbus(*args: str) -> subprocess.CompletedProcess | None:
    global _bloqueado_apparmor
    try:
        r = subprocess.run(["gdbus", "call", "--session", *args], capture_output=True, text=True, timeout=4)
    except Exception:
        return None
    if r.returncode != 0 and "AccessDenied" in (r.stderr or "") and "AppArmor" in (r.stderr or ""):
        if not _bloqueado_apparmor:
            log.warning("[SPOTIFY] AppArmor recusou o comando de midia: o JARVIS foi iniciado de um "
                        "processo confinado (ex.: terminal do VS Code). Inicie por um terminal normal "
                        "ou pelo servico do usuario.")
        _bloqueado_apparmor = True
    return r


def _rodando() -> bool:
    r = _gdbus("--dest", "org.freedesktop.DBus", "--object-path", "/org/freedesktop/DBus",
               "--method", "org.freedesktop.DBus.NameHasOwner", _MPRIS)
    return bool(r and "true" in r.stdout)


def _abrir_app(espera_s: float = 12.0) -> bool:
    if _rodando():
        return True
    cmd = ["spotify"] if shutil.which("spotify") else ["gtk-launch", "spotify_spotify"]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        log.warning("[SPOTIFY] nao abriu: %s", e)
        return False
    fim = time.time() + espera_s
    while time.time() < fim:
        if _rodando():
            time.sleep(1.5)  # o player aceita comandos um instante depois de aparecer
            return True
        time.sleep(0.3)
    return False


def tocar_uri(uri: str) -> bool:
    if not re.fullmatch(r"spotify:[a-z]+:[A-Za-z0-9]+", uri):
        return False
    if not _abrir_app():
        return False
    r = _gdbus("--dest", _MPRIS, "--object-path", "/org/mpris/MediaPlayer2",
               "--method", "org.mpris.MediaPlayer2.Player.OpenUri", uri)
    ok = bool(r and r.returncode == 0)
    if not ok:
        log.warning("[SPOTIFY] OpenUri falhou: %s", (r.stderr if r else "sem gdbus")[:200])
    return ok


def abrir_uri_no_app(uri: str) -> bool:
    """Reserva sem MPRIS: o proprio app navega ate a musica (o play fica com o usuario)."""
    if not re.fullmatch(r"spotify:[a-z]+:[A-Za-z0-9]+", uri):
        return False
    cmd = ["spotify", f"--uri={uri}"] if shutil.which("spotify") else ["xdg-open", uri]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except Exception:
        return False


def abrir_busca(consulta: str) -> bool:
    """Sem chaves: abre o app na tela de busca (o usuario escolhe)."""
    if not _abrir_app():
        return False
    _gdbus("--dest", _MPRIS, "--object-path", "/org/mpris/MediaPlayer2",
           "--method", "org.mpris.MediaPlayer2.Player.OpenUri", f"spotify:search:{consulta}")
    return True
