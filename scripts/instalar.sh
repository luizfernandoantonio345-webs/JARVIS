#!/usr/bin/env bash
# Instala a Sexta-Feira no Linux (feito para Ubuntu/Debian). Pode rodar de novo: so faz o que falta.
#
#   ./scripts/instalar.sh                 instala, perguntando antes de cada passo grande
#   ./scripts/instalar.sh --sem-perguntas aceita os passos comuns; NUNCA usa sudo nem roda
#                                         script da internet (mostra o comando e segue)
#   ./scripts/instalar.sh --so-verificar  so mostra o que falta; nao muda nada
#
# Nunca sobrescreve o .env. Todo comando com sudo aparece na tela antes e espera o "s".
# Saida: 0 pronto, 1 falta algo essencial.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"
PY="$RAIZ/.venv/bin/python"
REQ="backend/requirements.txt"
MARCA=".venv/.requisitos-instalados"
WHISPER="models/whisper/models--Systran--faster-whisper-small"
SO_VERIFICAR=0; SEM_PERGUNTAS=0
PENDENTE=()

for a in "$@"; do
    case "$a" in
        --so-verificar)  SO_VERIFICAR=1 ;;
        --sem-perguntas) SEM_PERGUNTAS=1 ;;
        -h|--help|--ajuda) sed -n '2,11s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) printf 'Opção desconhecida: %s (veja --ajuda)\n' "$a" >&2; exit 2 ;;
    esac
done

titulo() { printf '\n%s\n' "$*"; }
ok()     { printf '  [ok]    %s\n' "$*"; }
info()   { printf '  [..]    %s\n' "$*"; }
aviso()  { printf '  [aviso] %s\n' "$*"; }
falta()  { printf '  [falta] %s\n' "$*"; PENDENTE+=("$*"); }      # essencial
mostrar() { printf '\n              %s\n\n' "$*"; }
tem()    { command -v "$1" >/dev/null 2>&1; }

ler_sim() {
    local r=""
    printf '  %s [s/N] ' "$1"
    read -r r || true
    echo
    [[ "$r" =~ ^([sS]|[sS][iI][mM])$ ]]
}
# Passo comum: --sem-perguntas ja e o sim.
perguntar() { (( SEM_PERGUNTAS )) || ler_sim "$1"; }
# sudo e script da internet: so com alguem respondendo.
perguntar_sempre() { (( ! SEM_PERGUNTAS )) && ler_sim "$1"; }

ler_env() {       # ler_env CHAVE PADRAO: le o .env sem executar o arquivo
    local v
    v="$(grep -E "^$1=" .env 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '\r' || true)"
    printf '%s' "${v:-$2}"
}

# ── Este computador ─────────────────────────────────────────
PYTHON=""; VRAM=0; RAM_GB=0; MODELO=""

achar_python() {
    local p
    for p in python3.12 python3.11 python3.13 python3; do
        tem "$p" || continue
        if "$p" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 13))' 2>/dev/null; then
            PYTHON="$p"; return 0
        fi
    done
    return 1
}

ver_maquina() {
    titulo "Este computador"
    [[ "$(uname -s)" == Linux ]] || { falta "este instalador é para Linux; no Windows use start.bat"; return; }
    tem apt-get || aviso "não achei o apt-get: instale os pacotes do sistema pelo gerenciador da sua distribuição"
    if [[ -x "$PY" ]] || achar_python; then ok "Python $([[ -x "$PY" ]] && "$PY" -V 2>&1 || "$PYTHON" -V 2>&1)"
    else falta "Python 3.11, 3.12 ou 3.13: sudo apt install python3 python3-venv"; fi

    if tem nvidia-smi; then
        VRAM="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -n1 | tr -dc '0-9' || true)"
        VRAM="${VRAM:-0}"
    fi
    RAM_GB="$(awk '/^MemTotal/ {printf "%d", $2/1048576 + 0.5}' /proc/meminfo 2>/dev/null || echo 0)"
    # O maior que cabe com folga para o Whisper (~450 MB) e o contexto.
    if   (( VRAM >= 5500 )); then MODELO="qwen2.5:7b"
    elif (( VRAM >= 3500 || RAM_GB >= 8 )); then MODELO="qwen2.5:3b"
    else MODELO="qwen2.5:1.5b"; fi
    if (( VRAM > 0 )); then ok "GPU NVIDIA com $VRAM MB: caminho com GPU, modelo $MODELO"
    else info "sem GPU NVIDIA: caminho pelo processador, modelo $MODELO (responde mais devagar)"; fi

    local livre preciso=8
    (( VRAM == 0 )) || preciso=15
    [[ ! -f "$MARCA" ]] || preciso=2
    livre=$(( $(df -Pk "$RAIZ" | awk 'NR==2 {print $4}') / 1048576 ))
    if (( livre >= preciso )); then ok "espaço em disco: $livre GB livres"
    else falta "espaço em disco: $livre GB livres, são precisos uns $preciso GB"; fi
}

# ── Pacotes do sistema ──────────────────────────────────────
ver_pacotes() {
    titulo "Programas do sistema"
    local pac=()
    tem curl || pac+=(curl)
    tem ffmpeg || pac+=(ffmpeg)
    tem xclip || pac+=(xclip)
    tem tesseract || pac+=(tesseract-ocr tesseract-ocr-por)
    { ldconfig -p 2>/dev/null || true; } | grep libportaudio >/dev/null || pac+=(libportaudio2)
    if [[ ! -x "$PY" && -n "$PYTHON" ]] && ! "$PYTHON" -c 'import ensurepip, venv' 2>/dev/null; then
        pac+=("$PYTHON-venv")
    fi
    if (( ${#pac[@]} == 0 )); then ok "nada faltando"; return; fi

    aviso "faltam: ${pac[*]} (áudio, leitura de imagem e área de transferência dependem deles)"
    info "o comando abaixo usa sudo:"
    mostrar "sudo apt-get install -y ${pac[*]}"
    (( SO_VERIFICAR )) && return
    if tem apt-get && perguntar_sempre "Rodar esse comando agora?"; then
        sudo apt-get install -y "${pac[@]}" || aviso "o apt não terminou; rode o comando acima à mão"
    fi
}

# ── Ambiente Python ─────────────────────────────────────────
ver_python() {
    titulo "Ambiente Python"
    local soma; soma="$(sha256sum "$REQ" | cut -d' ' -f1)"
    if [[ -x "$PY" && "$(cat "$MARCA" 2>/dev/null || true)" == "$soma" ]]; then ok ".venv em dia"; return; fi
    # .venv feito a mao ou pelo uv: se o essencial importa, nao mexe nele.
    if [[ -x "$PY" && ! -f "$MARCA" ]] && "$PY" -c 'import fastapi, uvicorn, faster_whisper' 2>/dev/null; then
        ok ".venv já existe e funciona"; return
    fi
    if (( SO_VERIFICAR )); then falta "bibliotecas Python em .venv: ./scripts/instalar.sh"; return; fi
    [[ -x "$PY" || -n "$PYTHON" ]] || return 0
    if ! perguntar "Baixar as bibliotecas para .venv? (alguns GB; pode levar vários minutos)"; then
        falta "bibliotecas Python em .venv"; return
    fi
    if [[ ! -x "$PY" ]] && ! "$PYTHON" -m venv .venv; then
        falta "criar o .venv: sudo apt install $PYTHON-venv"; return
    fi
    "$PY" -m pip --version >/dev/null 2>&1 || "$PY" -m ensurepip --upgrade >/dev/null 2>&1 || true
    # Sem GPU, a versao comum do torch traz gigabytes de bibliotecas da NVIDIA a toa.
    if (( VRAM == 0 )) && ! "$PY" -c 'import torch' 2>/dev/null; then
        "$PY" -m pip install torch --index-url https://download.pytorch.org/whl/cpu \
            || { falta "bibliotecas Python: o download falhou; rode de novo para continuar"; return; }
    fi
    if "$PY" -m pip install -r "$REQ"; then
        printf '%s\n' "$soma" > "$MARCA"; ok "bibliotecas instaladas"
    else falta "bibliotecas Python: o download falhou; rode de novo para continuar"; fi
}

# ── .env ────────────────────────────────────────────────────
trocar_env() { sed -i "s|^$1=.*|$1=$2|" .env; }

ver_env() {
    titulo "Configuração"
    if [[ -f .env ]]; then ok ".env já existe (não mexi nele)"; return; fi
    if (( SO_VERIFICAR )); then falta "arquivo .env: ./scripts/instalar.sh"; return; fi
    ( umask 077; cp .env.example .env ); chmod 600 .env
    trocar_env JARVIS_MODEL "$MODELO"
    # So este PC: o exemplo escuta na rede toda, e sem JARVIS_SECRET_KEY nao ha senha.
    trocar_env JARVIS_HOST 127.0.0.1
    (( VRAM == 0 )) || trocar_env JARVIS_GPU_GB $(( (VRAM + 512) / 1024 ))
    ok ".env criado (modelo $MODELO, aberto só para este PC)"
}

# ── Ollama e modelo ─────────────────────────────────────────
ver_ollama() {
    titulo "Modelo de linguagem"
    local url modelo
    url="$(ler_env JARVIS_OLLAMA_URL http://127.0.0.1:11434)"
    modelo="$(ler_env JARVIS_MODEL "$MODELO")"
    no_ar() { curl -s --connect-timeout 2 --max-time 5 "$url/api/tags" >/dev/null 2>&1; }

    if ! tem ollama; then
        info "o Ollama roda o modelo neste PC. O instalador oficial dele (usa sudo) é:"
        mostrar "curl -fsSL https://ollama.com/install.sh | sh"
        if (( ! SO_VERIFICAR )) && perguntar_sempre "Baixar e rodar esse script do ollama.com agora?"; then
            curl -fsSL https://ollama.com/install.sh | sh || true
        fi
        if ! tem ollama; then falta "Ollama: instale com o comando acima (ou veja https://ollama.com/download)"; return; fi
    fi
    if ! no_ar && (( ! SO_VERIFICAR )); then
        if systemctl cat ollama.service >/dev/null 2>&1; then
            info "o Ollama está parado. Para ligar (usa sudo):"
            mostrar "sudo systemctl start ollama"
            if perguntar_sempre "Rodar agora?"; then sudo systemctl start ollama || true; fi
        else
            nohup ollama serve >/dev/null 2>&1 &
        fi
        for _ in 1 2 3 4 5 6 7 8; do no_ar && break; sleep 1; done
    fi
    if ! no_ar; then falta "Ollama não responde em $url: sudo systemctl start ollama"; return; fi
    ok "Ollama respondendo"

    if ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -Fx -e "$modelo" -e "$modelo:latest" >/dev/null; then
        ok "modelo $modelo presente"
    elif (( ! SO_VERIFICAR )) && perguntar "Baixar o modelo $modelo? (de 1 a 5 GB, conforme o modelo)" && ollama pull "$modelo"; then
        ok "modelo $modelo baixado"
    else falta "modelo $modelo: ollama pull $modelo"; fi
}

ver_whisper() {
    titulo "Escuta (Whisper)"
    if [[ -d "$WHISPER" ]]; then ok "modelo de voz para texto presente"; return; fi
    if (( ! SO_VERIFICAR )) && [[ -x "$PY" ]] && perguntar "Baixar o modelo que transforma fala em texto? (uns 500 MB)"; then
        if "$PY" -c "from faster_whisper import download_model; download_model('small', cache_dir='models/whisper')"; then
            ok "modelo de voz para texto baixado"; return
        fi
    fi
    aviso "sem o Whisper ela não ouve, mas dá para digitar; ele é baixado no primeiro início"
}

# ── Subir ───────────────────────────────────────────────────
ver_servico() {
    titulo "Iniciar"
    local url; url="http://127.0.0.1:$(ler_env JARVIS_PORT 8000)"
    responde() { curl -sf --connect-timeout 2 --max-time 5 "$url/health" >/dev/null 2>&1; }

    if responde; then ok "a Sexta-Feira já está no ar: $url"; return; fi
    if (( SO_VERIFICAR )); then info "a Sexta-Feira não está rodando agora"; return; fi
    if (( ${#PENDENTE[@]} )); then return; fi
    if ! systemctl --user is-active --quiet graphical-session.target 2>/dev/null; then
        info "sem sessão gráfica do systemd aqui. Para iniciar: ./start.sh"; return
    fi
    if ! perguntar "Instalar como serviço? (inicia com a sessão, ícone no menu, atalho Super+J, backup diário)"; then
        info "Para iniciar à mão: ./start.sh"; return
    fi
    if bash scripts/instalar_servico.sh && responde; then
        ok "/health respondeu em $url"
        if (( ! SEM_PERGUNTAS )); then nohup bash scripts/jarvis-abrir.sh >/dev/null 2>&1 & fi
    else falta "o serviço não subiu: journalctl --user -u jarvis -n 60 --no-pager"; fi
}

echo; echo "Sexta-Feira: $( (( SO_VERIFICAR )) && echo verificação || echo instalação )"
if [[ -n "${SUDO_USER:-}" && $EUID -eq 0 ]]; then
    echo "Rode sem sudo: os arquivos ficariam do root. Eu mostro quando precisar dele." >&2; exit 1
fi
ver_maquina
if (( ! SO_VERIFICAR && ${#PENDENTE[@]} )); then
    titulo "Resolva isto e rode de novo:"; printf '  - %s\n' "${PENDENTE[@]}"; exit 1
fi
ver_pacotes; ver_python; ver_env; ver_ollama; ver_whisper; ver_servico

if (( ${#PENDENTE[@]} )); then
    titulo "Ainda falta:"; printf '  - %s\n' "${PENDENTE[@]}"
    echo; echo "Depois rode de novo: ./scripts/instalar.sh"; exit 1
fi
titulo "Tudo certo. Pergunte a ela \"o que falta configurar?\" para ver os recursos opcionais."
