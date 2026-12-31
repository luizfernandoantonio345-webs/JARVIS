"""Demonstracao: do comando falado ate a musica tocando no Spotify.

Rode num terminal NORMAL (Ctrl+Alt+T, fora do VS Code):

    cd ~/projetos/JARVIS
    .venv/bin/python scripts/demo_spotify.py "Sexta-Feira, abre o Spotify e toca Sprinter"

Opcoes:
    --pausar 8     pausa depois de 8 s (padrao: continua tocando)
    --sem-tocar    mostra tudo, mas nao manda o app tocar (ensaio)
"""
import argparse
import os
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [RAIZ, os.path.join(RAIZ, "backend")]
os.chdir(os.path.join(RAIZ, "backend"))

import logging  # noqa: E402
logging.disable(logging.WARNING)

import config  # noqa: E402,F401  (carrega o .env)
from services import command_agent as ca  # noqa: E402
from services import spotify_control as sp  # noqa: E402

# ── visual ────────────────────────────────────────────────────────────────────
C, V, A, R, D, N, B = "\033[96m", "\033[92m", "\033[93m", "\033[91m", "\033[2m", "\033[0m", "\033[1m"


def etapa(n, titulo):
    print(f"\n{C}{B}[{n}/5]{N} {B}{titulo}{N}")
    time.sleep(0.35)


def item(txt, cor=""):
    print(f"      {cor}{txt}{N}")


def falha(txt):
    print(f"\n      {R}✘ {txt}{N}\n")
    sys.exit(1)


def ms(t0):
    return f"{D}({(time.perf_counter() - t0) * 1000:.0f} ms){N}"


# ── demo ──────────────────────────────────────────────────────────────────────
ap = argparse.ArgumentParser()
ap.add_argument("frase", nargs="?", default="Sexta-Feira, abre o Spotify e toca Sprinter")
ap.add_argument("--pausar", type=float, default=0)
ap.add_argument("--sem-tocar", action="store_true")
args = ap.parse_args()

print(f"\n{C}{B}  SEXTA-FEIRA  ×  Spotify{N}")
print(f"{D}  do comando de voz à música tocando — Web API + MPRIS (D-Bus){N}")
print(f"{D}  {'─' * 58}{N}")

etapa(1, "Comando recebido")
item(f"“{args.frase}”", A)

etapa(2, "Entendimento (texto → intenção estruturada)")
t0 = time.perf_counter()
intencao = ca.entender(args.frase, "demo", usar_llm=True)
if not intencao or intencao["intent"] not in ("tocar", "perguntar"):
    falha(f"não entendi como pedido de música: {intencao}")
if intencao["intent"] == "perguntar":
    item(f"Faltou o nome da música → Sexta-Feira pergunta: “{intencao['texto']}”", A)
    sys.exit(0)
tipo = "playlist" if (intencao.get("tipo") == "playlist" or ca._eh_genero(intencao["busca"])) else "track"
item(f"intenção : tocar música   {ms(t0)}")
item(f"busca    : {intencao['busca']}")
item(f"onde     : {intencao.get('plataforma') or 'padrão (Spotify)'}")
item(f"tipo     : {'playlist (gênero)' if tipo == 'playlist' else 'faixa'}")

etapa(3, "Conexão com a API do Spotify")
if not sp.configurado():
    falha("chaves ausentes: JARVIS_SPOTIFY_CLIENT_ID / _SECRET no .env")
t0 = time.perf_counter()
sp._obter_token() or falha("o Spotify recusou as credenciais")
cid = os.getenv("JARVIS_SPOTIFY_CLIENT_ID", "")
item(f"{V}✔ autenticado{N} (Client Credentials · app {cid[:4]}…{cid[-4:]})   {ms(t0)}")

etapa(4, "Busca e escolha do melhor resultado")
t0 = time.perf_counter()
lista, escolhido = sp.candidatos(intencao["busca"], tipo)
escolhido or falha(f"nada encontrado para “{intencao['busca']}”")
tempo = ms(t0)
for c in lista[:4]:
    marca = f"{V}✔{N}" if c["uri"] == escolhido["uri"] else f"{D}·{N}"
    cor = B if c["uri"] == escolhido["uri"] else D
    item(f"{marca} {cor}{c['nome'][:44]} — {c['artista'][:28]}{N}")
item(f"{D}ranking do Spotify + semelhança com o que foi falado{N}   {tempo}")

etapa(5, "Tocar no app do Spotify")
if args.sem_tocar:
    item(f"{A}(ensaio: não enviei o comando de tocar){N}")
else:
    rotulo = open("/proc/self/attr/current").read().strip("\x00\n ")
    if rotulo != "unconfined":
        falha(f"este terminal é '{rotulo}': use um terminal normal (Ctrl+Alt+T), fora do VS Code")
    t0 = time.perf_counter()
    sp.tocar_uri(escolhido["uri"]) or falha("o Spotify não aceitou o comando")
    agora = None
    for _ in range(20):
        time.sleep(0.25)
        agora = sp.tocando_agora()
        if agora and agora["status"] == "Playing":
            break
    if not agora or agora["status"] != "Playing":
        falha("o comando foi aceito, mas o Spotify não começou a tocar")
    item(f"{V}{B}▶ Tocando agora:{N} {B}{agora['titulo']}{N} — {agora['artista']}   {ms(t0)}")

nome = ca._nome_falado(escolhido["nome"])
fala = (f"Tocando a playlist {nome}, no Spotify." if tipo == "playlist"
        else f"Tocando {nome}, de {escolhido['artista']}, no Spotify.")
print(f"\n  {C}{B}Sexta-Feira:{N} “{fala}”\n")

if args.pausar and not args.sem_tocar:
    time.sleep(args.pausar)
    sp.pausar() and print(f"  {D}(pausado após {args.pausar:.0f} s){N}\n")
