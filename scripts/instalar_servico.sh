#!/usr/bin/env bash
# Instala a Sexta-Feira como servico do usuario: sobe sozinho ao entrar no Ubuntu,
# reinicia se cair, ganha icone no menu e abre a interface ao entrar.
#
#   ./scripts/instalar_servico.sh              instala e inicia
#   ./scripts/instalar_servico.sh --sem-janela instala sem abrir a interface ao entrar
#   ./scripts/instalar_servico.sh desinstalar  remove tudo (nao apaga o projeto)
#
# Rode num terminal normal (Ctrl+Alt+T). Nao precisa de sudo.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SYSTEMD="$HOME/.config/systemd/user"
APPS="$HOME/.local/share/applications"
AUTOSTART="$HOME/.config/autostart"

ok()   { printf '  \033[92m✔\033[0m %s\n' "$*"; }
info() { printf '  \033[96m…\033[0m %s\n' "$*"; }
die()  { printf '  \033[91m✘ %s\033[0m\n' "$*" >&2; exit 1; }

# Atalho global Super+J (GNOME, atalho personalizado) -> scripts/jarvis-ouvir.sh
KB_SCHEMA="org.gnome.settings-daemon.plugins.media-keys"
KB_PATH="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/jarvis/"
TECLA="${JARVIS_ATALHO:-<Super>j}"

atalho_instalar() {
    command -v gsettings >/dev/null || { info "gsettings ausente: atalho não configurado"; return; }
    local lista; lista="$(gsettings get "$KB_SCHEMA" custom-keybindings)"
    if [[ "$lista" != *"$KB_PATH"* ]]; then
        if [[ "$lista" == "@as []" || "$lista" == "[]" ]]; then lista="['$KB_PATH']"
        else lista="${lista%]}, '$KB_PATH']"; fi
        gsettings set "$KB_SCHEMA" custom-keybindings "$lista"
    fi
    local k="$KB_SCHEMA.custom-keybinding:$KB_PATH"
    gsettings set "$k" name "Sexta-Feira: ouvir"
    gsettings set "$k" command "$RAIZ/scripts/jarvis-ouvir.sh"
    gsettings set "$k" binding "$TECLA"
}

atalho_remover() {
    command -v gsettings >/dev/null || return 0
    local lista; lista="$(gsettings get "$KB_SCHEMA" custom-keybindings)"
    lista="$(printf '%s' "$lista" | sed -E "s#,? *'$KB_PATH'##; s#\[, *#[#")"
    [[ "$lista" == "[]" ]] && lista="@as []"
    gsettings set "$KB_SCHEMA" custom-keybindings "$lista"
    gsettings reset-recursively "$KB_SCHEMA.custom-keybinding:$KB_PATH" 2>/dev/null || true
}

gerar() {  # gerar <modelo.in> <destino>
    sed "s|@RAIZ@|$RAIZ|g" "$RAIZ/deploy/linux/$1" > "$2"
}

if [[ "${1:-}" == "desinstalar" ]]; then
    systemctl --user disable --now jarvis.service jarvis-backup.timer 2>/dev/null || true
    rm -f "$SYSTEMD/jarvis.service" "$SYSTEMD/jarvis-backup.service" "$SYSTEMD/jarvis-backup.timer" \
          "$APPS/jarvis.desktop" "$AUTOSTART/jarvis.desktop"
    atalho_remover
    systemctl --user daemon-reload
    ok "Sexta-Feira removida do início automático (o projeto continua em $RAIZ)."
    exit 0
fi

echo; echo "  Instalando a Sexta-Feira como serviço do usuário"; echo

[[ -f "$RAIZ/.env" ]] || die ".env não encontrado em $RAIZ"
[[ -x "$RAIZ/.venv/bin/python" ]] || die ".venv não encontrado (veja o README)"
systemctl --user is-active --quiet graphical-session.target \
    || die "Rode de dentro da sua sessão gráfica (terminal normal, Ctrl+Alt+T)."

# Uma Sexta-Feira rodando a mão (./start.sh) ocupa a porta e o serviço nao sobe.
PORTA="$(grep -E '^JARVIS_PORT=' "$RAIZ/.env" | tail -n1 | cut -d= -f2-)"; PORTA="${PORTA:-8000}"
if ss -ltn "sport = :$PORTA" | grep -q LISTEN && ! systemctl --user is-active --quiet jarvis.service; then
    die "Já existe uma Sexta-Feira rodando na porta $PORTA (./start.sh?). Encerre com Ctrl+C e rode de novo."
fi

chmod +x "$RAIZ/start.sh" "$RAIZ/scripts/jarvis-abrir.sh" "$RAIZ/scripts/jarvis-ouvir.sh"
mkdir -p "$SYSTEMD" "$APPS" "$AUTOSTART"

gerar jarvis.service.in "$SYSTEMD/jarvis.service";  ok "serviço: $SYSTEMD/jarvis.service"
gerar jarvis-backup.service.in "$SYSTEMD/jarvis-backup.service"
cp "$RAIZ/deploy/linux/jarvis-backup.timer" "$SYSTEMD/jarvis-backup.timer"
gerar jarvis.desktop.in "$APPS/jarvis.desktop";     ok "ícone no menu de aplicativos"
if [[ "${1:-}" == "--sem-janela" ]]; then
    rm -f "$AUTOSTART/jarvis.desktop";               ok "interface NÃO abre sozinha ao entrar"
else
    gerar jarvis-autostart.desktop.in "$AUTOSTART/jarvis.desktop"
    ok "interface abre sozinha ao entrar (a palavra \"JARVIS\" só é ouvida com ela aberta)"
fi
atalho_instalar;                                     ok "atalho ${TECLA/<Super>/Super+} → falar com a Sexta-Feira"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true

systemctl --user daemon-reload
systemctl --user enable jarvis.service >/dev/null 2>&1; ok "início automático ativado"
systemctl --user enable --now jarvis-backup.timer >/dev/null 2>&1
ok "backup diário em ~/.local/share/jarvis/backups (últimos 14 dias)"
info "iniciando o serviço (o modelo leva alguns segundos para carregar)..."
systemctl --user restart jarvis.service

for _ in $(seq 1 120); do
    curl -s --connect-timeout 2 "http://127.0.0.1:$PORTA/health" >/dev/null && break
    systemctl --user is-failed --quiet jarvis.service && break
    sleep 1
done
if curl -s --connect-timeout 2 "http://127.0.0.1:$PORTA/health" >/dev/null; then
    ok "Sexta-Feira online em http://localhost:$PORTA"
else
    die "não subiu. Veja: journalctl --user -u jarvis -n 60 --no-pager"
fi

cat <<EOF

  Pronto. Comandos úteis:
    status     systemctl --user status jarvis
    logs       journalctl --user -u jarvis -f
    reiniciar  systemctl --user restart jarvis
    parar      systemctl --user stop jarvis     (libera a GPU)
    backup     .venv/bin/python scripts/backup.py   (--listar para ver)
    remover    ./scripts/instalar_servico.sh desinstalar

  Abra pelo menu (ícone Sexta-Feira) ou: ./scripts/jarvis-abrir.sh
  Falar sem dizer "Sexta-Feira": Super+J (de novo para encerrar)

EOF
