#!/usr/bin/env bash
# Deixa o notebook ACESSÍVEL de qualquer lugar mesmo com a tampa fechada:
# na tomada, fechar a tampa NÃO suspende -> continua no Tailscale e a Sexta-Feira
# responde de onde você estiver. (A tela apaga; o consumo é baixo.)
# Rode UMA vez, no PC:  sudo ./scripts/pc-sempre-acessivel.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Precisa de sudo. Rodando de novo com sudo..."
  exec sudo "$0" "$@"
fi

install -d /etc/systemd/logind.conf.d
cat > /etc/systemd/logind.conf.d/jarvis-ficar-acordado.conf <<'CONF'
[Login]
# Sexta-Feira: com a tampa fechada o notebook continua ligado (na tomada),
# pra ficar acessível pelo Tailscale de qualquer lugar.
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
CONF

# GNOME: nunca suspender na tomada por inatividade (reforço; já costuma estar assim)
if command -v sudo >/dev/null; then
  SUDO_USER_ID="$(id -u "${SUDO_USER:-$USER}")"
  sudo -u "${SUDO_USER:-$USER}" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${SUDO_USER_ID}/bus" \
    gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' 2>/dev/null || true
fi

systemctl restart systemd-logind
echo
echo "Pronto. Agora, NA TOMADA, você pode fechar a tampa e o notebook continua"
echo "ligado e acessível pelo Tailscale. (Tela apaga, mas a Sexta-Feira segue de pé.)"
echo "Confira com: systemctl status systemd-logind --no-pager | head"
