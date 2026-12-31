#!/usr/bin/env bash
# Microfone limpo para a Sexta-Feira: supressao de ruido + cancelamento de eco
# (WebRTC, modulo que ja vem no PipeWire do Ubuntu; nada para instalar).
#
#   ./scripts/microfone_limpo.sh            explica, pergunta e liga
#   ./scripts/microfone_limpo.sh desligar   desfaz: volta ao microfone de antes
#   ./scripts/microfone_limpo.sh status     so olha, nao muda nada
#   (--sim no fim pula a pergunta)
#
# Por que: o microfone digital do notebook tem chiado constante (~-34 dBFS,
# medido em 28/11) e a voz baixa some no chiado -- nem o Whisper entende.
# E a voz da Sexta-Feira pela caixa de som volta pelo microfone.
set -euo pipefail
NO="jarvis_mic_limpo"
CONF="$HOME/.config/pipewire/pipewire.conf.d/60-jarvis-mic-limpo.conf"
ANTES="${XDG_STATE_HOME:-$HOME/.local/state}/jarvis/microfone_antes"    # nome do microfone padrao de antes
ESPERA="${JARVIS_MIC_ESPERA:-10}"

explicar() {
    cat <<TXT
  O que este script faz (so no seu usuario, sem sudo e sem instalar nada):
    1. cria o arquivo $CONF
       com um microfone virtual, "Microfone limpo (Sexta-Feira)": o som do seu microfone
       passa pelo filtro WebRTC do PipeWire, que tira ruido e o eco da caixa de som;
    2. reinicia o som (pipewire e wireplumber): musica e chamadas param por uns 3 s;
    3. faz do microfone limpo o padrao e reinicia a Sexta-Feira, se ela estiver no ar.
  Nao mexe na saida de som nem no arquivo principal do PipeWire. Se algo falhar, desfaz sozinho.
  Para desfazer quando quiser:  ./scripts/microfone_limpo.sh desligar
TXT
}

reiniciar_audio() {
    systemctl --user restart pipewire pipewire-pulse wireplumber
}

reiniciar_friday() {
    if systemctl --user is-active --quiet jarvis.service; then
        systemctl --user restart jarvis.service
        echo "  ✔ Sexta-Feira reiniciada"
    fi
}

padrao_atual() {
    wpctl inspect @DEFAULT_AUDIO_SOURCE@ 2>/dev/null | sed -n 's/.*node\.name = "\(.*\)".*/\1/p' | sed -n 1p || true
}

# Numero do no com esse nome. A lista vai inteira para a variavel antes do awk:
# com "pw-cli | awk ... exit", o pipefail derrubava o script no meio. E nada de
# \s: o awk do Ubuntu (mawk) nao conhece, e o microfone nunca era achado.
id_de() {
    local nos
    nos="$(pw-cli ls Node 2>/dev/null || true)"
    awk -v alvo="node.name = \"$1\"" '
        /^[ \t]*id [0-9]+/ { id = $2; gsub(",", "", id) }
        !achou && index($0, alvo) { print id; achou = 1 }' <<<"$nos"
}

esperar_no() {      # o PipeWire leva alguns segundos para subir
    local id="" i
    for ((i = 0; i <= ESPERA; i++)); do
        id="$(id_de "$1")"
        if [[ -n "$id" ]]; then echo "$id"; return 0; fi
        sleep 1
    done
    return 1
}

desfazer() {
    local antes="" id=""
    rm -f "$CONF"
    reiniciar_audio || echo "  ! reinicie a sessao para o som voltar ao normal"
    if [[ -f "$ANTES" ]]; then antes="$(<"$ANTES")"; fi
    if [[ -n "$antes" ]] && id="$(esperar_no "$antes")"; then
        wpctl set-default "$id" || true
        echo "  ✔ microfone padrao de volta: $antes"
    else
        echo "  ✔ filtro removido; o sistema escolhe o microfone padrao"
    fi
    rm -f "$ANTES"
}

ACAO="ligar"; SIM=0
for a in "$@"; do
    case "$a" in
        ligar|status) ACAO="$a" ;;
        desligar|desfazer) ACAO="desligar" ;;
        --sim|-s) SIM=1 ;;
        -h|--help|ajuda) explicar; exit 0 ;;
        *) echo "  ✘ nao conheco \"$a\". Use: ligar, desligar, status ou ajuda" >&2; exit 2 ;;
    esac
done

if [[ "$(uname -s)" != "Linux" ]]; then echo "  ✘ so funciona no Linux com PipeWire" >&2; exit 1; fi
if [[ "$(id -u)" == 0 && "${JARVIS_MIC_TESTE:-0}" != 1 ]]; then
    echo "  ✘ rode sem sudo: o som e do seu usuario" >&2; exit 1
fi
for c in systemctl pw-cli wpctl; do
    if ! command -v "$c" >/dev/null; then echo "  ✘ falta o comando $c (PipeWire/WirePlumber)" >&2; exit 1; fi
done

if [[ "$ACAO" == "status" ]]; then
    if [[ -f "$CONF" ]]; then echo "  filtro: ligado ($CONF)"; else echo "  filtro: desligado"; fi
    echo "  microfone padrao: $(padrao_atual)"
    exit 0
fi

if [[ "$ACAO" == "desligar" ]]; then
    if [[ ! -f "$CONF" && ! -f "$ANTES" ]]; then echo "  o microfone limpo ja esta desligado"; exit 0; fi
    desfazer
    reiniciar_friday
    exit 0
fi

explicar
if [[ "$SIM" == 0 ]]; then
    r=""
    read -r -p "  Continuar? [s/N] " r || true
    if [[ ! "$r" =~ ^[sS] ]]; then echo "  nada foi mudado"; exit 0; fi
fi

ATUAL="$(padrao_atual)"
if [[ -n "$ATUAL" && "$ATUAL" != "$NO" ]]; then      # rodar duas vezes nao perde o original
    mkdir -p "$(dirname "$ANTES")"
    printf '%s\n' "$ATUAL" > "$ANTES"
fi

trap 'echo "  ✘ algo falhou; desfazendo" >&2; trap - ERR INT TERM; desfazer; exit 1' ERR INT TERM
mkdir -p "$(dirname "$CONF")"
cat > "$CONF" <<'CONFIG'
# Sexta-Feira: microfone com supressao de ruido + cancelamento de eco (WebRTC).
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
      source.props  = { node.name = "jarvis_mic_limpo" node.description = "Microfone limpo (Sexta-Feira)" }
    }
    flags = [ nofail ]
  }
]
CONFIG
reiniciar_audio
ID="$(esperar_no "$NO")"
wpctl set-default "$ID"
trap - ERR INT TERM
echo "  ✔ 'Microfone limpo (Sexta-Feira)' e agora o microfone padrao"
reiniciar_friday
echo "  Se piorar algo (chamadas, gravacoes):  ./scripts/microfone_limpo.sh desligar"
