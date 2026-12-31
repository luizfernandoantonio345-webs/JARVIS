#!/usr/bin/env bash
# Atalho global (Super+J): a Sexta-Feira comeca a ouvir sem precisar dizer "Sexta-Feira".
# Apertar de novo durante a escuta encerra. Se a interface estiver fechada,
# abre a janela (ela e quem grava o microfone).
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORTA="$(grep -E '^JARVIS_PORT=' "$RAIZ/.env" 2>/dev/null | tail -n1 | cut -d= -f2-)"
URL="http://127.0.0.1:${PORTA:-8000}"
avisar() { command -v notify-send >/dev/null && notify-send -t 3000 -i "$RAIZ/deploy/linux/jarvis.svg" "Sexta-Feira" "$1"; }

# Segurar as teclas faz o GNOME repetir o atalho a cada ~30 ms: cada repeticao
# alternava ouvir/parar e a escuta terminava desligada. So vale 1 toque a cada 0,8 s.
TRAVA="${XDG_RUNTIME_DIR:-/tmp}/jarvis-ouvir.ultimo"
agora="$(date +%s%3N)"
ultimo="$(cat "$TRAVA" 2>/dev/null || echo 0)"
(( agora - ultimo < 800 )) && { echo "$agora" > "$TRAVA"; exit 0; }
echo "$agora" > "$TRAVA"

resp="$(curl -s --max-time 3 -X POST "$URL/voice/ouvir")" || resp=""
janelas="$(printf '%s' "$resp" | grep -oE '"janelas":[0-9]+' | cut -d: -f2)"

if [[ -z "$janelas" || "$janelas" == "0" ]]; then
    avisar "Abrindo a Sexta-Feira… aperte Super+J de novo quando a janela aparecer."
    exec "$RAIZ/scripts/jarvis-abrir.sh"
fi
