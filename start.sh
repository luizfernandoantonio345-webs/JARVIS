#!/usr/bin/env bash
# start.sh -- Sobe o JARVIS no Linux (equivalente ao start.bat do Windows).
# Usa o Ollama do HOST (nao o do docker-compose, que roda sem GPU).
# Uso: ./start.sh        (Ctrl+C encerra o backend)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

ok()   { printf '[OK] %s\n' "$*"; }
info() { printf '[..] %s\n' "$*"; }
die()  { printf '[ERRO] %s\n' "$1" >&2; shift; for l in "$@"; do printf '       %s\n' "$l" >&2; done; exit 1; }

# Le uma chave do .env sem executar o arquivo como shell.
env_get() {
    local key="$1" default="${2:-}" val
    val="$(grep -E "^${key}=" .env 2>/dev/null | tail -n1 | cut -d= -f2- || true)"
    printf '%s' "${val:-$default}"
}

echo
echo " ============================================="
echo "  J.A.R.V.I.S. -- Neural Core (Linux)"
echo " ============================================="
echo

# ── [1] .env ────────────────────────────────────────────────
[[ -f .env ]] || die ".env nao encontrado." "Crie com: cp .env.example .env  e ajuste JARVIS_MODEL."
MODEL="$(env_get JARVIS_MODEL)"
OLLAMA_URL="$(env_get JARVIS_OLLAMA_URL http://127.0.0.1:11434)"
HOST="$(env_get JARVIS_HOST 127.0.0.1)"
PORT="$(env_get JARVIS_PORT 8000)"
[[ -n "$MODEL" ]] || die "JARVIS_MODEL vazio no .env." "Defina um modelo que exista em 'ollama list', ex: JARVIS_MODEL=qwen2.5-coder:7b"
ok ".env carregado (modelo: $MODEL)"

# ── [2] venv ────────────────────────────────────────────────
[[ -f .venv/bin/activate ]] || die ".venv nao encontrado." \
    "Crie com: uv venv --python 3.12 .venv" \
    "Depois:   uv pip install --python .venv/bin/python -r backend/requirements.txt"
# shellcheck disable=SC1091
source .venv/bin/activate
python -c "import fastapi, uvicorn" 2>/dev/null || die "Dependencias do backend ausentes no .venv." \
    "Rode: uv pip install --python .venv/bin/python -r backend/requirements.txt"
ok "Python venv ativo ($(python --version 2>&1))"

# ── [3] Ollama ──────────────────────────────────────────────
command -v ollama >/dev/null || die "Comando 'ollama' nao encontrado." "Instale em: https://ollama.com/download/linux"

ollama_up() { curl -s --connect-timeout 2 "$OLLAMA_URL/api/tags" >/dev/null; }

info "Verificando Ollama em $OLLAMA_URL..."
if ! ollama_up; then
    if systemctl list-unit-files ollama.service >/dev/null 2>&1; then
        info "Servico ollama inativo -- iniciando (pode pedir senha do sudo)..."
        sudo systemctl start ollama || die "Nao consegui iniciar o servico ollama." \
            "Veja o motivo com: journalctl -u ollama -n 50 --no-pager"
    else
        info "Sem servico systemd -- iniciando 'ollama serve' em segundo plano..."
        nohup ollama serve >/tmp/ollama-serve.log 2>&1 &
    fi
    for _ in $(seq 1 15); do ollama_up && break; sleep 1; done
    ollama_up || die "Ollama nao respondeu em $OLLAMA_URL apos 15s." \
        "Confira: systemctl status ollama   e   journalctl -u ollama -n 50 --no-pager"
fi
ok "Ollama online"

# ── [4] Modelo presente localmente ──────────────────────────
if ! ollama list | awk 'NR>1 {print $1}' | grep -Fxq "$MODEL"; then
    die "Modelo '$MODEL' (JARVIS_MODEL no .env) nao existe localmente." \
        "Modelos disponiveis: $(ollama list | awk 'NR>1 {print $1}' | paste -sd' ')" \
        "Ajuste JARVIS_MODEL no .env ou baixe com: ollama pull $MODEL" \
        "Lembre: VRAM de 6 GB -> no maximo 8B em Q4."
fi
ok "Modelo $MODEL disponivel"

# ── [5] Porta livre ─────────────────────────────────────────
if ss -ltn "sport = :$PORT" 2>/dev/null | grep -q LISTEN; then
    die "A porta $PORT ja esta em uso (JARVIS ja rodando?)." \
        "Veja quem usa: ss -ltnp 'sport = :$PORT'" \
        "Encerre esse processo ou mude JARVIS_PORT no .env."
fi

# ── [6] Ambiente ────────────────────────────────────────────
mkdir -p data
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
export PYTHONIOENCODING=utf-8
export OLLAMA_KEEP_ALIVE=30m

# ── [7] Backend ─────────────────────────────────────────────
info "Iniciando backend JARVIS em $HOST:$PORT..."
python -m uvicorn backend.main:app --host "$HOST" --port "$PORT" --log-level warning &
UVICORN_PID=$!
trap 'echo; info "Encerrando JARVIS..."; kill "$UVICORN_PID" 2>/dev/null || true; wait "$UVICORN_PID" 2>/dev/null || true; ok "JARVIS encerrado."' INT TERM

for _ in $(seq 1 60); do
    kill -0 "$UVICORN_PID" 2>/dev/null || die "O backend encerrou durante a inicializacao." "Rode manualmente para ver o traceback:" \
        "source .venv/bin/activate && python -m uvicorn backend.main:app --port $PORT"
    curl -s --connect-timeout 2 "http://127.0.0.1:$PORT/health" >/dev/null && break
    sleep 1
done
curl -s --connect-timeout 2 "http://127.0.0.1:$PORT/health" >/dev/null \
    || die "Backend nao respondeu em /health apos 60s." "Verifique a saida acima."
ok "Backend online"

# ── [8] Pre-aquece o modelo (evita a latencia da 1a mensagem) ──
curl -s --max-time 60 "$OLLAMA_URL/api/generate" \
    -d "{\"model\":\"$MODEL\",\"prompt\":\"ready\",\"stream\":false,\"keep_alive\":\"30m\"}" >/dev/null 2>&1 &

echo
echo " ============================================="
echo "  JARVIS ONLINE"
echo
echo "  Interface : http://localhost:$PORT"
echo "  API Docs  : http://localhost:$PORT/docs"
echo "  Health    : http://localhost:$PORT/health"
echo "  Modelo    : $MODEL"
echo
echo "  Ctrl+C para encerrar."
echo " ============================================="
echo

wait "$UVICORN_PID"
