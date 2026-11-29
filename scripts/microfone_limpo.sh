#!/usr/bin/env bash
# Microfone limpo para o JARVIS: supressao de ruido + cancelamento de eco
# (WebRTC, modulo que ja vem no PipeWire do Ubuntu; nada para instalar).
#
#   ./scripts/microfone_limpo.sh            liga e vira o microfone padrao
#   ./scripts/microfone_limpo.sh desligar   volta ao microfone original
#
# Por que: o microfone digital do notebook tem chiado constante (~-34 dBFS,
# medido em 28/11) e a voz baixa some no chiado -- nem o Whisper entende.
# E a voz do JARVIS pela caixa de som volta pelo microfone.
set -euo pipefail
CONF="$HOME/.config/pipewire/pipewire.conf.d/60-jarvis-mic-limpo.conf"

reiniciar_audio() {
    systemctl --user restart pipewire pipewire-pulse wireplumber
    sleep 3
}

if [[ "${1:-}" == "desligar" ]]; then
    rm -f "$CONF"
    reiniciar_audio
    systemctl --user is-active --quiet jarvis.service && systemctl --user restart jarvis.service
    echo "  ✔ microfone original de volta"
    exit 0
fi

mkdir -p "$(dirname "$CONF")"
cat > "$CONF" <<'EOF'
# JARVIS: microfone com supressao de ruido + cancelamento de eco (WebRTC).
# monitor.mode: usa o que toca na saida padrao como referencia do eco, sem
# trocar a saida de som do sistema. Desfazer: scripts/microfone_limpo.sh desligar
context.modules = [
  { name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      monitor.mode = true
      aec.args = {
        webrtc.noise_suppression = true
        webrtc.high_pass_filter = true
        webrtc.extended_filter = true
        webrtc.gain_control = false
      }
      capture.props = { node.name = "capture.jarvis_ec" node.passive = true }
      source.props  = { node.name = "jarvis_mic_limpo" node.description = "Microfone limpo (JARVIS)" }
    }
  }
]
EOF
reiniciar_audio

ID="$(pw-cli ls Node 2>/dev/null | awk '/^\s*id [0-9]+/{id=$2} /node.name = "jarvis_mic_limpo"/{gsub(",","",id); print id; exit}')"
if [[ -z "$ID" ]]; then
    echo "  ✘ o microfone limpo nao apareceu; desfazendo"; rm -f "$CONF"; reiniciar_audio; exit 1
fi
wpctl set-default "$ID"
echo "  ✔ 'Microfone limpo (JARVIS)' e agora o microfone padrao"
if systemctl --user is-active --quiet jarvis.service; then
    systemctl --user restart jarvis.service
    echo "  ✔ JARVIS reiniciado com o microfone novo"
fi
echo "  Se piorar algo (chamadas, gravacoes):  ./scripts/microfone_limpo.sh desligar"
