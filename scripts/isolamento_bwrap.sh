#!/usr/bin/env bash
# Deixa o bubblewrap (isolamento do codigo que a Sexta-Feira escreve) criar a rede
# isolada tambem quando roda pelo servico da Sexta-Feira.
#
# Por que: no Ubuntu 24.04 o AppArmor so deixa programas com perfil proprio
# criarem "user namespaces". No terminal do VS Code funciona (o perfil do VS
# Code permite); no servico (systemd) o bwrap cai no perfil unprivileged_userns
# e nao consegue montar a rede isolada -- os testes rodam sem bloqueio de
# internet. Este e o perfil que o proprio Ubuntu documenta para o bwrap.
#
#   ./scripts/isolamento_bwrap.sh            instala o perfil (pede a senha do sudo)
#   ./scripts/isolamento_bwrap.sh desligar   remove
set -euo pipefail
PERFIL=/etc/apparmor.d/bwrap
if [[ "${1:-}" == "desligar" ]]; then
    sudo apparmor_parser -R "$PERFIL" 2>/dev/null || true
    sudo rm -f "$PERFIL"
    echo "  ✔ perfil removido"
    exit 0
fi
sudo tee "$PERFIL" >/dev/null <<'PERFIL'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,

  include if exists <local/bwrap>
}
PERFIL
sudo apparmor_parser -r "$PERFIL"
echo "  ✔ bubblewrap autorizado; reiniciando a Sexta-Feira..."
systemctl --user restart jarvis.service 2>/dev/null || true
echo "  ✔ pronto: os testes do codigo gerado voltam a rodar sem internet"
