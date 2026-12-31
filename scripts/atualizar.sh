#!/usr/bin/env bash
# Atualiza a Sexta-Feira pelo GitHub. Se a versao nova nao subir, volta sozinha.
#
#   ./scripts/atualizar.sh [ramo]          atualiza (padrao: main)
#   ./scripts/atualizar.sh --ver [ramo]    so mostra o que mudaria
#   ./scripts/atualizar.sh --voltar        volta para a versao de antes da ultima atualizacao
#   ./scripts/atualizar.sh [ramo] --trocar troca mesmo se a copia local tem commits proprios (ficam num ramo)
#
# Nada seu se perde: mudanca nao salva vai para um ramo copia-<data>, arquivo
# nao rastreado fica onde esta e os bancos sao copiados antes. Sem sudo.
# Saida: 0 certo, 1 falhou, 3 a copia local e o GitHub divergiram (nada mudou).
set -euo pipefail
shopt -s inherit_errexit          # falha dentro de $(...) tambem para tudo

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICO="jarvis.service"
REQ="backend/requirements.txt"
PY="$RAIZ/.venv/bin/python"

# Variavel do ambiente; senao a do .env, lida sem executar o arquivo; senao o padrao.
ler_env() {
    local v="${!1:-}"
    [[ -n "$v" ]] || v="$(grep -E "^$1=" "$RAIZ/.env" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '\r' || true)"
    printf '%s' "${v:-$2}"
}

ENDERECO="$(ler_env JARVIS_ATUALIZAR_URL https://github.com/luizfernandoantonio345-webs/JARVIS.git)"
RAMO="$(ler_env JARVIS_ATUALIZAR_RAMO main)"
ESPERA="$(ler_env JARVIS_ATUALIZAR_ESPERA 90)"
ESPACO_MB="$(ler_env JARVIS_ATUALIZAR_ESPACO_MB 1024)"
SAUDE="http://127.0.0.1:$(ler_env JARVIS_PORT 8000)/health"
ESTADO="$(ler_env JARVIS_EXTRAS_DIR "$RAIZ/backend/data/extras")/atualizacao"
NO_AR="$ESTADO/no_ar"                    # a Sexta-Feira escreve aqui, ao subir, a versao que carregou
ANTERIOR="$ESTADO/anterior"              # versao, ramo e versao nova da ultima atualizacao
PENDENTE="$ESTADO/dependencias_pendentes" # existe = instalacao cortada no meio

MODO=atualizar TROCAR=0 AVISAR=0 NADA=0
ANTES="" RAMO_ANTES="" NOVO="" RAMO_SHA="" COPIA="" UV="" TMP=""
MOTIVO="" PORQUE="" MENSAGEM="" LIGADO=1
MEXEU_CODIGO=0 MEXEU_DEPS=0 REGISTRAR=0

if [[ -t 1 ]]; then VERDE=$'\033[92m' AZUL=$'\033[96m' VERMELHO=$'\033[91m' FIM=$'\033[0m'
else VERDE="" AZUL="" VERMELHO="" FIM=""; fi
ok()     { printf '  %s✔%s %s\n' "$VERDE" "$FIM" "$*"; }
info()   { printf '  %s…%s %s\n' "$AZUL" "$FIM" "$*"; }
erro()   { printf '  %s✘ %s%s\n' "$VERMELHO" "$*" "$FIM" >&2; }
falhar() { MOTIVO="$1"; exit "${2:-1}"; }

# Sem ganchos nem limpeza em segundo plano (seguraria a trava), e sem usar ou
# pedir senha: o repositorio e publico.
g() {
    GIT_TERMINAL_PROMPT=0 git -c core.hooksPath=/dev/null -c gc.auto=0 -c maintenance.auto=false \
        -c credential.helper= -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 "$@"
}

# ── Guardar o que e do dono ──────────────────────────────────────────────────

nome_de_copia() {
    local base n=1 nome
    base="copia-$(date +%Y-%m-%d-%H%M%S)"; nome="$base"
    while g show-ref --verify --quiet "refs/heads/$nome"; do n=$((n + 1)); nome="$base-$n"; done
    printf '%s' "$nome"
}

# Mudancas nao salvas viram um commit num ramo novo, sem tocar nos arquivos.
guardar_mudancas() {
    if g diff --quiet HEAD --; then return 0; fi
    local arvore sha quem=()
    git config user.email >/dev/null || quem=(-c user.name=Sexta-Feira -c user.email=friday@localhost)
    cp "$(git rev-parse --git-path index)" "$TMP/indice"
    GIT_INDEX_FILE="$TMP/indice" g add -u
    arvore="$(GIT_INDEX_FILE="$TMP/indice" g write-tree)"
    sha="$(g "${quem[@]}" commit-tree "$arvore" -p HEAD -m "Copia das mudancas nao salvas, antes de atualizar")"
    COPIA="$(nome_de_copia)"
    g branch "$COPIA" "$sha"
    ok "suas mudanças não salvas estão no ramo $COPIA"
}

# Garante um ramo copia-* neste commit e devolve o nome dele.
guardar_commits() {
    local ja; ja="$(g for-each-ref --points-at "$1" --format='%(refname:short)' 'refs/heads/copia-*' | head -n1)"
    if [[ -z "$ja" ]]; then ja="$(nome_de_copia)"; g branch "$ja" "$1"; fi
    printf '%s' "$ja"
}

copiar_bancos() {
    local destino; destino="$ESTADO/bancos/$(date +%Y-%m-%d-%H%M%S)"
    (umask 077; timeout 300 "$PY" - "$RAIZ" "$destino" "$ESTADO") <<'PY' || falhar "não consegui copiar os bancos de dados"
import shutil, sqlite3, sys
from pathlib import Path
raiz, destino, estado = map(Path, sys.argv[1:4])
dados = raiz / "backend/data"
bancos = [raiz / "memory.db", raiz / "data/jarvis_memory.db"]
bancos += [p for p in dados.rglob("*.db") if estado.resolve() not in p.resolve().parents]
n = 0
for orig in bancos:
    if not orig.is_file():
        continue
    copia = destino / orig.relative_to(raiz)
    copia.parent.mkdir(parents=True, exist_ok=True)
    src, dst = sqlite3.connect(orig, timeout=30), sqlite3.connect(copia)
    try:
        src.backup(dst)
    except sqlite3.DatabaseError as e:
        if "not a database" not in str(e):
            raise
        dst.close()
        shutil.copy2(orig, copia)          # so tem o nome .db
    finally:
        src.close(); dst.close()
    n += 1
for velha in sorted(p for p in destino.parent.glob("*") if p.is_dir())[:-5]:
    shutil.rmtree(velha)
print(f"  ✔ {n} banco(s) copiado(s) para {destino}" if n else "  … nenhum banco de dados para copiar")
PY
}

# ── Conferir e baixar ────────────────────────────────────────────────────────

conferir_pasta() {
    command -v git >/dev/null || falhar "falta o programa git"
    [[ "$(git rev-parse --show-toplevel 2>/dev/null)" == "$(pwd -P)" ]] || falhar "$RAIZ não é um repositório git"
    git check-ref-format --branch "$RAMO" >/dev/null 2>&1 || falhar "nome de ramo inválido: $RAMO"
    ANTES="$(git rev-parse --verify HEAD)"
    RAMO_ANTES="$(git symbolic-ref --quiet --short HEAD || true)"
}

conferir_pc() {
    [[ -z "$(git ls-files -u)" && ! -d "$(git rev-parse --git-path rebase-merge)" && ! -d "$(git rev-parse --git-path rebase-apply)" ]] \
        || falhar "há um merge ou rebase pela metade; termine ou cancele antes"
    [[ -x "$PY" ]] || falhar ".venv não encontrado em $RAIZ (veja o README)"
    local p
    for p in curl systemctl timeout; do command -v "$p" >/dev/null || falhar "falta o programa $p"; done
    systemctl --user cat "$SERVICO" >/dev/null 2>&1 \
        || falhar "o serviço da Sexta-Feira não está instalado; rode ./scripts/instalar_servico.sh"
    if systemctl --user is-active --quiet "$SERVICO"; then LIGADO=1; else LIGADO=0; fi
    local livre bancos
    livre="$(df -Pm "$RAIZ" | awk 'NR==2 {print $4}')"
    bancos="$(find "$RAIZ/backend/data" "$RAIZ/data" "$RAIZ/memory.db" -name '*.db' -not -path "$ESTADO/*" -printf '%s\n' 2>/dev/null \
        | awk '{s+=$1} END {printf "%d", s/1048576}' || true)"
    ((livre >= ESPACO_MB + ${bancos:-0})) || falhar "pouco espaço em disco: ${livre} MB livres, preciso de $((ESPACO_MB + ${bancos:-0})) MB"
}

baixar() {
    local cod=0 raso=()
    timeout 40 git -c credential.helper= ls-remote --exit-code --heads "$ENDERECO" "refs/heads/$RAMO" >/dev/null 2>"$TMP/rede" </dev/null || cod=$?
    ((cod != 2)) || falhar "o ramo $RAMO não existe no GitHub"
    ((cod == 0)) || falhar "não consegui falar com o GitHub; confira a internet ($(tail -n1 "$TMP/rede" | sed -E 's#//[^/@ ]*@#//#g'))"
    [[ "$(git rev-parse --is-shallow-repository)" == false ]] || raso=(--unshallow)
    g fetch --quiet --no-tags "${raso[@]}" "$ENDERECO" "+refs/heads/$RAMO:refs/friday/$1" 2>"$TMP/rede" \
        || falhar "o download parou no meio; tente de novo ($(tail -n1 "$TMP/rede" | sed -E 's#//[^/@ ]*@#//#g'))"
    NOVO="$(git rev-parse --verify "refs/friday/$1^{commit}")"
}

contar()        { g rev-list --count --no-merges "$1..$2"; }
novidades()     { local n; n="$(contar "$1" "$2")"; if ((n == 1)); then printf '1 novidade'; else printf '%s novidades' "$n"; fi; }
tem_tudo()      { g merge-base --is-ancestor "$NOVO" "$ANTES"; }
divergiu()      { ! g merge-base --is-ancestor "$ANTES" "$NOVO"; }
muda_deps()     { [[ -e "$PENDENTE" ]] || ! g diff --quiet "$ANTES" "$NOVO" -- "$REQ"; }

# Arquivo seu, fora do git, no lugar de um que a versao nova traz: o git recusa
# (ou, se ele esta no .gitignore, passa por cima calado).
no_caminho() {
    local f
    while IFS= read -r -d '' f; do
        if [[ -e "$f" || -L "$f" ]] && ! git ls-files --error-unmatch -- ":(literal)$f" >/dev/null 2>&1; then printf '%s ' "$f"; fi
    done < <(g diff --no-renames --name-only --diff-filter=A -z "$ANTES" "$NOVO")
}

ver() {
    baixar ver
    if tem_tudo; then echo "Já está na versão mais nova de $RAMO (${ANTES:0:7})."
    else
        echo "Há $(novidades "$ANTES" "$NOVO") em $RAMO (${ANTES:0:7} → ${NOVO:0:7}):"
        g log --no-merges --format='  - %s' "$ANTES..$NOVO" | cut -c1-140
        if muda_deps; then echo "  ! As dependências mudam: demora alguns minutos a mais."; fi
        if divergiu; then echo "  ! Sua cópia tem $(contar "$NOVO" "$ANTES") commit(s) que não estão no GitHub: use --trocar."; fi
        local f; f="$(no_caminho)"
        if [[ -n "$f" ]]; then echo "  ! Tire do caminho antes: $f"; fi
    fi
    if ! g diff --quiet HEAD --; then echo "  ! Há mudanças não salvas aqui; numa atualização elas vão para um ramo copia-<data>."; fi
}

# ── Dependencias ─────────────────────────────────────────────────────────────

achar_uv() {     # o PATH do servico nao tem ~/.local/bin
    local c
    for c in "$(command -v uv || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [[ -n "$c" && -x "$c" ]]; then UV="$c"; return 0; fi
    done
    "$PY" -m pip --version >/dev/null 2>&1 || falhar "não achei nem uv nem pip para instalar as dependências"
}

pacotes() {
    local acao="$1"; shift
    if [[ -n "$UV" ]]; then "$UV" pip "$acao" --python "$PY" "$@"; else "$PY" -m pip "$acao" "$@"; fi
}

# Antes de trocar o codigo: a Sexta-Feira no ar continua com os arquivos dela.
instalar_deps() {
    g cat-file -e "$NOVO:$REQ" 2>/dev/null || return 0
    if ! muda_deps; then ok "dependências iguais"; return 0; fi
    achar_uv
    info "instalando as dependências novas (pode levar alguns minutos)..."
    g show "$NOVO:$REQ" > "$TMP/requirements.txt"
    pacotes freeze > "$TMP/pacotes-antes" 2>/dev/null || falhar "não consegui listar as dependências atuais"
    MEXEU_DEPS=1; : > "$PENDENTE"
    pacotes install -r "$TMP/requirements.txt" > "$TMP/instalar.log" 2>&1 \
        || falhar "as dependências novas não instalaram: $(grep -v '^ *$' "$TMP/instalar.log" | tail -n1 | cut -c1-200)"
    ok "dependências instaladas"
}

# Reinstala so os pacotes que mudaram: "-r requirements" antigo aceitaria os novos (>=).
voltar_deps() {
    pacotes freeze > "$TMP/pacotes-agora" 2>/dev/null
    grep -vxFf "$TMP/pacotes-agora" "$TMP/pacotes-antes" > "$TMP/pacotes-voltar"
    if [[ -s "$TMP/pacotes-voltar" ]] && ! pacotes install --no-deps -r "$TMP/pacotes-voltar" >/dev/null 2>&1; then
        erro "não consegui voltar estas dependências: $(tr '\n' ' ' < "$TMP/pacotes-voltar")"
        return 1
    fi
    rm -f "$PENDENTE"
    ok "dependências de antes no lugar"
}

# ── Codigo ───────────────────────────────────────────────────────────────────

trocar_codigo() {
    MEXEU_CODIGO=1
    g reset -q --hard
    if [[ -n "$RAMO" ]]; then g checkout -q --no-track -B "$RAMO" "$NOVO"; else g checkout -q --detach "$NOVO"; fi
    [[ "$(git rev-parse HEAD)" == "$NOVO" ]] || falhar "o código não trocou de versão"
    ok "código na versão ${NOVO:0:7}"
}

voltar_codigo() {
    g reset -q --hard
    if [[ -n "$RAMO_ANTES" ]]; then g checkout -q -f --no-track -B "$RAMO_ANTES" "$ANTES"; else g checkout -q -f --detach "$ANTES"; fi
    if [[ -n "$RAMO" && "$RAMO" != "$RAMO_ANTES" ]]; then
        if [[ -n "$RAMO_SHA" ]]; then g update-ref "refs/heads/$RAMO" "$RAMO_SHA"; else g branch -q -D "$RAMO" 2>/dev/null; fi
    fi
    [[ -z "$COPIA" ]] || g restore -q --source="$COPIA" --worktree -- .
    if [[ "$(git rev-parse HEAD)" != "$ANTES" ]]; then
        erro "o código não voltou sozinho. Rode: git checkout -f ${RAMO_ANTES:-$ANTES} && git reset --hard $ANTES"
        return 1
    fi
    ok "código de volta na versão ${ANTES:0:7}"
}

# ── Servico ──────────────────────────────────────────────────────────────────

do_servico() { systemctl --user show -p "$1" --value "$SERVICO" 2>/dev/null || true; }

# A versao $1 sabe dizer que e ela? (o extra existe nela e nao foi desligado)
se_identifica() {
    [[ ",$(ler_env JARVIS_EXTRAS_OFF "" | tr -d " ")," != *,atualizacao,* ]] && g cat-file -e "$1:backend/extras/atualizacao.py" 2>/dev/null
}

# Reinicia e espera a versao $1 responder. Falhou: 1, com o motivo em PORQUE.
subir() {
    local pid reinicios fim no_ar
    pid="$(do_servico MainPID)"
    rm -f "$NO_AR"
    info "reiniciando a Sexta-Feira (até ${ESPERA} s)..."
    timeout 120 systemctl --user restart "$SERVICO" || { PORQUE="o serviço não reiniciou"; return 1; }
    reinicios="$(do_servico NRestarts)"; reinicios="${reinicios:-0}"
    fim=$((SECONDS + ESPERA))
    PORQUE="ela não respondeu em ${ESPERA} s"
    while ((SECONDS < fim)); do
        if curl -sf --max-time 3 "$SAUDE" >/dev/null 2>&1; then
            if se_identifica "$1"; then
                no_ar="$(cat "$NO_AR" 2>/dev/null || true)"
                [[ "$no_ar" != "$1" ]] || return 0
                PORQUE="ela respondeu, mas não confirmou que é a versão ${1:0:7}"
            elif [[ "$(do_servico MainPID)" != "$pid" ]]; then return 0
            fi
        fi
        if systemctl --user is-failed --quiet "$SERVICO"; then PORQUE="o serviço parou com erro"; return 1; fi
        local agora; agora="$(do_servico NRestarts)"
        if ((${agora:-0} >= reinicios + 2)); then PORQUE="ela cai logo ao abrir"; return 1; fi
        sleep 1
    done
    return 1
}

# ── Fim: certo, errado ou interrompido ───────────────────────────────────────

anotar_resultado() {     # o extra "atualizacao" le e conta para o dono
    ((REGISTRAR)) || return 0
    "$PY" - "$ESTADO/resultado.json" "$1" "$AVISAR" "$ANTES" "$(git rev-parse HEAD)" "$MENSAGEM" <<'PY' || true
import json, os, sys, time
arq, ok, avisar, antes, agora, msg = sys.argv[1:7]
with open(arq + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"quando": time.time(), "ok": ok == "1", "avisar": avisar == "1",
               "antes": antes, "agora": agora, "mensagem": msg}, f, ensure_ascii=False)
os.replace(arq + ".tmp", arq)
PY
}

desfazer() {
    local certo=1
    if ((MEXEU_CODIGO)); then
        echo "  Últimas linhas do registro:" >&2
        timeout 10 journalctl --user -u "$SERVICO" -n 15 --no-pager 2>/dev/null | sed 's/^/    /' >&2
    fi
    info "voltando para a versão ${ANTES:0:7}..."
    if ((MEXEU_CODIGO)); then voltar_codigo || certo=0; fi
    if ((MEXEU_DEPS)); then voltar_deps || certo=0; fi
    if ((MEXEU_CODIGO)); then
        if ((!LIGADO)); then systemctl --user stop "$SERVICO"
        elif subir "$ANTES"; then ok "Sexta-Feira no ar na versão ${ANTES:0:7}"
        else erro "a versão anterior também não subiu: $PORQUE"; certo=0; fi
    fi
    if ((certo)); then MENSAGEM="A atualização não deu certo: $MOTIVO. Voltei para a versão anterior."
    else MENSAGEM="A atualização não deu certo: $MOTIVO. Não consegui voltar por completo; veja: journalctl --user -u jarvis -n 60"; fi
}

ao_sair() {
    local cod=$?
    trap '' INT TERM HUP PIPE            # um segundo Ctrl+C nao corta a volta
    trap - EXIT
    set +e
    if ((cod)); then
        if [[ -z "$MOTIVO" ]]; then
            if ((cod > 128)); then MOTIVO="foi interrompida"; else MOTIVO="um passo falhou (código $cod)"; fi
        fi
        erro "$MOTIVO"
        if ((MEXEU_CODIGO || MEXEU_DEPS)); then desfazer; erro "$MENSAGEM"
        else MENSAGEM="${MENSAGEM:-Não atualizei: $MOTIVO. Continuo na mesma versão.}"; fi
        anotar_resultado 0
    fi
    [[ -z "$TMP" ]] || rm -rf "$TMP"
    exit "$cod"
}

# ── Os dois caminhos ─────────────────────────────────────────────────────────

decidir_novo() {
    if [[ "$MODO" == voltar ]]; then
        [[ -s "$ANTERIOR" ]] || falhar "não há atualização anterior para desfazer"
        local depois ramo; { read -r NOVO; read -r RAMO; read -r depois; } < "$ANTERIOR"
        g cat-file -e "$NOVO^{commit}" 2>/dev/null || falhar "a versão anterior não está mais neste repositório"
        if [[ "$ANTES" == "$NOVO" ]]; then MENSAGEM="Já estou na versão anterior (${NOVO:0:7})."; NADA=1
        elif [[ "$ANTES" != "$depois" ]]; then
            ramo="$(guardar_commits "$ANTES")"
            ok "seus commits estão no ramo $ramo"
        fi
        return 0
    fi
    info "procurando novidades em $RAMO..."
    baixar atualizar
    if tem_tudo; then MENSAGEM="Já está na versão mais nova (${ANTES:0:7})."; NADA=1; return 0; fi
    if divergiu; then
        local ramo; ramo="$(guardar_commits "$ANTES")"
        if ((!TROCAR)); then
            info "sua cópia tem $(contar "$NOVO" "$ANTES") commit(s) que não estão no GitHub; guardei no ramo $ramo."
            info "para usar a versão do GitHub mesmo assim: ./scripts/atualizar.sh $RAMO --trocar"
            MENSAGEM="Não atualizei: a cópia deste PC tem mudanças próprias que não estão no GitHub. Para trocar mesmo assim, rode ./scripts/atualizar.sh $RAMO --trocar."
            falhar "sua cópia e o GitHub seguiram caminhos diferentes; nada mudou" 3
        fi
        ok "seus commits estão no ramo $ramo"
    fi
}

principal() {
    while (($#)); do
        case "$1" in
            --ver) MODO=ver ;;
            --voltar) MODO=voltar ;;
            --trocar) TROCAR=1 ;;
            --avisar) AVISAR=1 ;;         # pedido na conversa: a Sexta-Feira conta o resultado
            -h|--ajuda|--help) sed -n '2,11s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
            -*) falhar "opção desconhecida: $1 (veja --ajuda)" ;;
            *) RAMO="$1" ;;
        esac
        shift
    done
    cd "$RAIZ"
    export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    TMP="$(mktemp -d)"
    conferir_pasta
    if [[ "$MODO" == ver ]]; then ver; exit 0; fi

    mkdir -p "$ESTADO"; chmod 700 "$ESTADO"
    exec 9>>"$ESTADO/trava"
    flock -n 9 || falhar "já há uma atualização em andamento"
    [[ -x "$PY" ]] && REGISTRAR=1
    conferir_pc
    decidir_novo                         # solto, e nao num "if": ali o set -e nao vale
    if ((NADA)); then ok "$MENSAGEM"; anotar_resultado 1; exit 0; fi
    local f; f="$(no_caminho)"
    [[ -z "$f" ]] || falhar "estes arquivos seus estão no lugar de arquivos novos; mude o nome deles: $f"

    if [[ -n "$RAMO" && "$RAMO" != "$RAMO_ANTES" ]]; then
        RAMO_SHA="$(git rev-parse --verify --quiet "refs/heads/$RAMO" || true)"
        if [[ -n "$RAMO_SHA" ]] && ! g merge-base --is-ancestor "$RAMO_SHA" "$NOVO"; then
            local ramo; ramo="$(guardar_commits "$RAMO_SHA")"
            ok "o seu ramo $RAMO de antes está em $ramo"
        fi
    fi
    guardar_mudancas
    copiar_bancos
    instalar_deps
    trocar_codigo
    subir "$NOVO" || falhar "$PORQUE"

    MEXEU_CODIGO=0 MEXEU_DEPS=0          # daqui em diante nada desfaz: a versao nova esta no ar
    rm -f "$PENDENTE"
    printf '%s\n' "$ANTES" "$RAMO_ANTES" "$NOVO" > "$ANTERIOR"
    if [[ "$MODO" == voltar ]]; then MENSAGEM="Voltei para a versão anterior (${NOVO:0:7})."
    else MENSAGEM="Atualização concluída, com $(novidades "$ANTES" "$NOVO")."; fi
    if [[ -n "$COPIA" ]]; then MENSAGEM+=" As mudanças que não estavam salvas ficaram no ramo $COPIA."; fi
    if ((!LIGADO)); then systemctl --user stop "$SERVICO" || true; info "ela estava desligada; desliguei de novo"; fi
    ok "$MENSAGEM"
    anotar_resultado 1
    if ! g diff --quiet "$ANTES" "$NOVO" -- deploy/linux; then
        info "o serviço ou o ícone mudou: rode ./scripts/instalar_servico.sh para usar o novo"
    fi
    if [[ "$MODO" != voltar ]]; then info "para voltar: ./scripts/atualizar.sh --voltar"; fi
}

trap ao_sair EXIT
trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP; trap 'exit 141' PIPE
# Numa funcao so: o bash ja leu tudo quando o git troca este arquivo por baixo.
principal "$@"
exit 0
