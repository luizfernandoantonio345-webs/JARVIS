#!/usr/bin/env bash
# Parear um dispositivo (celular) com a Sexta-Feira: desbane o IP e gera o token,
# depois imprime o link Tailscale com ?auth=... para abrir UMA vez no aparelho.
# O token fica salvo no navegador (localStorage) e todas as chamadas passam a
# levar o Bearer. Rode como o dono, no PC onde a Sexta-Feira roda.
#
# Uso:
#   scripts/parear-celular.sh                      # usa iphone-15-pro / IP do tailnet
#   scripts/parear-celular.sh "meu-android" 100.x.y.z
set -euo pipefail
cd "$(dirname "$0")/.."

DEV="${1:-iphone-15-pro}"
IP="${2:-}"

# Descobre o IP do dispositivo no tailnet se não foi passado
if [[ -z "$IP" ]]; then
  IP="$(tailscale status 2>/dev/null | awk -v d="$DEV" '$2==d{print $1}' | head -1)"
fi

# Domínio HTTPS do Tailscale Serve (contexto seguro -> microfone funciona)
BASE="$(tailscale status --json 2>/dev/null | grep -m1 '"DNSName"' | sed -E 's/.*"([^"]+)\.".*/\1/')"
[[ -n "$BASE" ]] && URLBASE="https://$BASE" || URLBASE="http://localhost:8000"

TOKEN="$(.venv/bin/python - "$DEV" "$IP" <<'PY'
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "backend"))
from pathlib import Path
dev, ip = sys.argv[1], sys.argv[2]
secret = next((l.split("=",1)[1].strip() for l in Path(".env").read_text().splitlines()
               if l.startswith("JARVIS_SECRET_KEY=")), "")
assert secret, "JARVIS_SECRET_KEY nao encontrada no .env"
from security.auth_manager import AuthManager
am = AuthManager(secret)
if ip:
    am.unblock_ip(ip)
print(am.generate_token(dev, ip_hint=ip))
PY
)"

LINK="$URLBASE/?auth=$TOKEN"
echo
echo "Dispositivo : $DEV"
[[ -n "$IP" ]] && echo "IP (desbanido): $IP"
echo "Abra ESTE link UMA vez no aparelho (depois o token fica salvo):"
echo
echo "  $LINK"
echo
if command -v qrencode >/dev/null 2>&1; then
  echo "Ou escaneie o QR Code:"
  qrencode -t ANSIUTF8 "$LINK"
else
  echo "(dica: 'sudo apt install qrencode' para gerar um QR Code aqui no terminal)"
fi
