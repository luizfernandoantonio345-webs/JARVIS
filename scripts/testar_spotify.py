"""Diagnostico do Spotify da Sexta-Feira. Rode num terminal NORMAL (Ctrl+Alt+T):

    cd ~/projetos/JARVIS && .venv/bin/python scripts/testar_spotify.py

Toca "Sprinter" por 4 segundos e pausa.
"""
import os
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [RAIZ, os.path.join(RAIZ, "backend")]
os.chdir(os.path.join(RAIZ, "backend"))

import config  # noqa: E402,F401  (carrega o .env)
from services import spotify_control as sp  # noqa: E402

ok = lambda m: print(f"  ✔ {m}")
falha = lambda m: (print(f"  ✘ {m}"), sys.exit(1))

print("1. Confinamento do terminal (AppArmor)")
rotulo = open("/proc/self/attr/current").read().strip("\x00\n ")
if rotulo != "unconfined":
    falha(f"este terminal e '{rotulo}': o Spotify (snap) vai recusar. Use Ctrl+Alt+T, fora do VS Code.")
ok("terminal nao confinado")

print("2. Spotify instalado e aberto")
sp.instalado() or falha("Spotify nao instalado: sudo snap install spotify")
sp._abrir_app() or falha("o Spotify nao abriu em 12 s")
ok("Spotify respondendo no D-Bus")

print("3. Chaves da API")
sp.configurado() or falha("JARVIS_SPOTIFY_CLIENT_ID/_SECRET vazios no .env")
sp._obter_token() or falha("o Spotify recusou as chaves (confira Client ID e Secret)")
ok("chaves aceitas")

print("4. Busca")
achado = sp.buscar("Sprinter Central Cee", "track") or falha("busca nao achou nada")
ok(f"achei: {achado['nome']} — {achado['artista']} ({achado['uri']})")

print("5. Tocar")
sp.tocar_uri(achado["uri"]) or falha("OpenUri recusado" + (" (AppArmor)" if sp.bloqueado_pelo_apparmor() else ""))
time.sleep(4)
r = sp._gdbus("--dest", sp._MPRIS, "--object-path", "/org/mpris/MediaPlayer2", "--method",
              "org.freedesktop.DBus.Properties.Get", "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
"Playing" in (r.stdout if r else "") or falha(f"nao esta tocando: {r.stdout if r else r}")
ok("tocando")
sp._gdbus("--dest", sp._MPRIS, "--object-path", "/org/mpris/MediaPlayer2", "--method",
          "org.mpris.MediaPlayer2.Player.Pause")
ok("pausado. Tudo certo: a Sexta-Feira consegue tocar no Spotify.")
