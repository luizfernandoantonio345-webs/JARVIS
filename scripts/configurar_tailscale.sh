#!/usr/bin/env bash
# Liga a Sexta-Feira ao Tailscale: acesso pelo iPhone/notebook, em casa e na rua,
# com HTTPS valido e SEM abrir a Sexta-Feira para a internet ou para a rede de casa.
#
#   ./scripts/configurar_tailscale.sh            configura
#   ./scripts/configurar_tailscale.sh desligar   tira a Sexta-Feira do Tailscale
#
# Como funciona: a Sexta-Feira continua escutando so em 127.0.0.1. O "tailscale
# serve" (NAO o "funnel", que seria publico) recebe as conexoes dos SEUS
# aparelhos na rede privada do Tailscale, com certificado HTTPS de verdade, e
# repassa para a Sexta-Feira. Ninguem fora da sua conta Tailscale alcanca.
#
# Antes (uma vez), num terminal normal:
#   curl -fsSL https://tailscale.com/install.sh | sh
#   sudo tailscale up --operator=$USER      (abre o navegador para criar/entrar na conta)
#   No painel https://login.tailscale.com/admin/dns : ative MagicDNS e "HTTPS Certificates".
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ok()   { printf '  \033[92m✔\033[0m %s\n' "$*"; }
info() { printf '  \033[96m…\033[0m %s\n' "$*"; }
die()  { printf '  \033[91m✘ %s\033[0m\n' "$1" >&2; for l in "${@:2}"; do printf '    %s\n' "$l" >&2; done; exit 1; }

command -v tailscale >/dev/null || die "Tailscale não instalado." \
    "Instale:  curl -fsSL https://tailscale.com/install.sh | sh" \
    "Depois:   sudo tailscale up --operator=\$USER"

PORTA="$(grep -E '^JARVIS_PORT=' "$RAIZ/.env" 2>/dev/null | tail -n1 | cut -d= -f2-)"; PORTA="${PORTA:-8000}"

if [[ "${1:-}" == "desligar" ]]; then
    tailscale serve reset && ok "Sexta-Feira fora do Tailscale (só neste PC de novo)."
    exit 0
fi

STATUS="$(tailscale status --json 2>/dev/null)" || die "Tailscale não está conectado." \
    "Rode:  sudo tailscale up --operator=\$USER"
NOME="$(printf '%s' "$STATUS" | python3 -c 'import sys,json;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
[[ -n "$NOME" && "$NOME" == *.ts.net ]] || die "Este PC não tem nome no Tailscale (MagicDNS desligado?)." \
    "Ative MagicDNS em https://login.tailscale.com/admin/dns"
ok "PC no Tailscale: $NOME"

info "publicando a Sexta-Feira só para os seus aparelhos (tailscale serve)..."
if ! tailscale serve --bg "http://127.0.0.1:$PORTA" >/tmp/jarvis-ts-serve.log 2>&1; then
    if grep -qi "operator\|access denied\|permission" /tmp/jarvis-ts-serve.log; then
        die "Sem permissão para o 'tailscale serve'." "Rode uma vez:  sudo tailscale set --operator=\$USER"
    fi
    if grep -qi "https" /tmp/jarvis-ts-serve.log; then
        die "HTTPS do Tailscale desligado." "Ative 'HTTPS Certificates' em https://login.tailscale.com/admin/dns"
    fi
    die "tailscale serve falhou:" "$(cat /tmp/jarvis-ts-serve.log)"
fi
ok "https://$NOME → Sexta-Feira (porta $PORTA, só na sua rede Tailscale)"

# Sites/apps que a Sexta-Feira cria (servidor proprio em 127.0.0.1:8010, outra
# origem: o codigo gerado nao roda dentro da Sexta-Feira) -> https://$NOME:8443
PORTA_CRIACOES="$(grep -E '^JARVIS_CRIACOES_PORTA=' "$RAIZ/.env" 2>/dev/null | tail -n1 | cut -d= -f2-)"; PORTA_CRIACOES="${PORTA_CRIACOES:-8010}"
if tailscale serve --bg --https=8443 "http://127.0.0.1:$PORTA_CRIACOES" >/tmp/jarvis-ts-serve.log 2>&1; then
    ok "https://$NOME:8443 → sites e apps criados pela Sexta-Feira"
else
    info "não publiquei os sites criados (porta 8443): $(head -c 200 /tmp/jarvis-ts-serve.log)"
fi

# O navegador do iPhone manda Origin https://<pc>.ts.net: a Sexta-Feira precisa
# aceitar essa origem (anti-CSRF / WebSocket), e so ela.
ORIGEM="https://$NOME"
ATUAL="$(grep -E '^JARVIS_CORS_ORIGINS=' "$RAIZ/.env" | tail -n1 | cut -d= -f2- || true)"
[[ -z "$ATUAL" ]] && ATUAL="http://localhost:$PORTA,http://127.0.0.1:$PORTA"
if [[ ",$ATUAL," != *",$ORIGEM,"* ]]; then
    NOVO="$ATUAL,$ORIGEM"
    if grep -qE '^JARVIS_CORS_ORIGINS=' "$RAIZ/.env"; then
        sed -i "s|^JARVIS_CORS_ORIGINS=.*|JARVIS_CORS_ORIGINS=$NOVO|" "$RAIZ/.env"
    else
        printf '\n# Origens aceitas (PC + Tailscale)\nJARVIS_CORS_ORIGINS=%s\n' "$NOVO" >> "$RAIZ/.env"
    fi
    ok "origem $ORIGEM liberada no .env"
fi

if systemctl --user is-active --quiet jarvis.service; then
    systemctl --user restart jarvis.service
    for _ in $(seq 1 120); do curl -s --connect-timeout 2 "http://127.0.0.1:$PORTA/health" >/dev/null && break; sleep 1; done
    ok "Sexta-Feira reiniciada"
fi

if curl -s --max-time 10 "https://$NOME/health" >/dev/null; then
    ok "teste: https://$NOME/health respondeu"
else
    info "o certificado HTTPS pode levar ~1 minuto na primeira vez; teste de novo depois"
fi

cat <<EOF

  No iPhone:
    1. Instale o app Tailscale (App Store) e entre com a MESMA conta.
    2. No Safari, abra:  https://$NOME
    3. Compartilhar → "Adicionar à Tela de Início": vira um app "Sexta-Feira".
    4. Toque no botão do microfone para falar (no iPhone o "Sexta-Feira" falado
       não é ouvido em segundo plano; o microfone é por toque).

  Os comandos do iPhone rodam NO PC (abrir app, tocar no Spotify do PC...),
  e a resposta fala no iPhone.

EOF
