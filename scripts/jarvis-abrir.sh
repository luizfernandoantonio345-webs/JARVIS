#!/usr/bin/env bash
# Abre a interface da Sexta-Feira numa janela propria do Chrome.
# Se o servico (systemd --user) nao estiver rodando, inicia e espera ficar pronto.
# Usado pelo icone do menu e pelo autostart (--ao-entrar).
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORTA="$(grep -E '^JARVIS_PORT=' "$RAIZ/.env" 2>/dev/null | tail -n1 | cut -d= -f2-)"
URL="http://localhost:${PORTA:-8000}"
AO_ENTRAR=0; [[ "${1:-}" == "--ao-entrar" ]] && AO_ENTRAR=1

avisar() { command -v notify-send >/dev/null && notify-send -i "$RAIZ/deploy/linux/jarvis.svg" "Sexta-Feira" "$1"; }
online() { curl -s --connect-timeout 2 "$URL/health" >/dev/null; }

if ! online; then
    if systemctl --user cat jarvis.service >/dev/null 2>&1; then
        systemctl --user start jarvis.service
        [[ $AO_ENTRAR == 0 ]] && avisar "Iniciando… (até 1 minuto)"
        for _ in $(seq 1 120); do online && break; sleep 1; done
    fi
    if ! online; then
        avisar "Não iniciou. Veja: journalctl --user -u jarvis -n 50"
        exit 1
    fi
fi

# Janela de app (sem abas/barra) num PERFIL PROPRIO do Chrome:
#  - processo separado, entao as flags valem mesmo com o Chrome normal aberto;
#  - --autoplay-policy: o audio da pagina comeca liberado. Sem isso o Chrome
#    deixa o microfone/bipe suspensos ate um clique NA pagina, e o Super+J
#    apertado com outra janela na frente nao funcionava.
# Na 1a vez o Chrome pergunta se o localhost pode usar o microfone.
# ?v=: pagina sempre nova, nunca uma copia antiga do cache do Chrome.
# Uma janela so: cada clique no icone abria outra, e as duas desenhavam o rosto e
# ouviam o microfone. A antiga fecha e a nova ja vem com a versao atual da tela.
curl -s --max-time 3 -X POST "$URL/voice/janela_nova" >/dev/null || true
PERFIL="$HOME/.local/share/jarvis/chrome"
mkdir -p "$PERFIL"
for nav in google-chrome google-chrome-stable chromium chromium-browser; do
    if command -v "$nav" >/dev/null; then
        exec "$nav" --user-data-dir="$PERFIL" --no-first-run --no-default-browser-check \
            --autoplay-policy=no-user-gesture-required --class=JARVIS --app="$URL/?v=$(date +%s)" >/dev/null 2>&1
    fi
done
exec xdg-open "$URL"
