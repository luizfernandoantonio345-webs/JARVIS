"""
seguranca.py -- Liga a autenticacao da Sexta-Feira (Guardian) e gera tokens.

Substitui o setup_security.bat / generate_token.bat do Windows.

  .venv/bin/python scripts/seguranca.py            # cria a chave (se faltar), libera o PC, gera token do iPhone
  .venv/bin/python scripts/seguranca.py iPad       # gera token para outro dispositivo
  .venv/bin/python scripts/seguranca.py --listar   # lista dispositivos com token
  .venv/bin/python scripts/seguranca.py --revogar iPhone

Regras:
  - O proprio PC (127.0.0.1 / ::1) fica na allowlist: a interface local abre sem token.
    O Tailscale nao herda essa liberacao: o uvicorn le o IP real (100.x) do
    X-Forwarded-For que o "tailscale serve" envia.
  - Cada outro dispositivo precisa abrir UMA vez o link com ?auth=TOKEN;
    o token fica salvo no navegador dele.
  - O link e gravado em ~/.config/jarvis/tokens/<dispositivo>.txt (permissao 600),
    nao aparece no terminal.
  - Depois de criar a chave, reinicie: systemctl --user restart jarvis
"""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
SAIDA = Path.home() / ".config" / "jarvis" / "tokens"
sys.path.insert(0, str(ROOT / "backend"))


def _garantir_chave() -> tuple[str, bool]:
    texto = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    m = re.search(r"^JARVIS_SECRET_KEY=(.*)$", texto, flags=re.MULTILINE)
    atual = (m.group(1).strip() if m else "")
    if len(atual) >= 16:
        return atual, False
    nova = secrets.token_hex(32)
    if m:
        texto = texto[: m.start()] + f"JARVIS_SECRET_KEY={nova}" + texto[m.end():]
    else:
        texto = texto.rstrip("\n") + f"\nJARVIS_SECRET_KEY={nova}\n"
    ENV.write_text(texto, encoding="utf-8")
    os.chmod(ENV, 0o600)
    return nova, True


def _url_tailscale() -> str:
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=5).stdout
        import json
        nome = json.loads(out)["Self"]["DNSName"].rstrip(".")
        return f"https://{nome}"
    except Exception:
        return "http://localhost:8000"


def main() -> int:
    args = sys.argv[1:]
    # "--help" ou opcao errada virava nome de dispositivo e ganhava um token
    if args and args[0].startswith("-") and args[0] not in ("--listar", "--revogar"):
        print(__doc__)
        return 0 if args[0] in ("-h", "--help") else 2
    chave, criada = _garantir_chave()
    os.environ["JARVIS_SECRET_KEY"] = chave

    from security.auth_manager import AuthManager
    auth = AuthManager(chave)

    if args[:1] == ["--listar"]:
        for t in auth.list_tokens():
            estado = "REVOGADO" if t.get("revoked") else "ativo"
            print(f"  {t['device_name']:<16} {estado:<9} usos={t.get('use_count', 0)}")
        print("  allowlist:", ", ".join(r["ip"] for r in auth.list_allowlisted_ips()) or "(vazia)")
        return 0
    if args[:1] == ["--revogar"] and len(args) == 2:
        ok = auth.revoke_token(args[1], reason="manual")
        print(f"  [{'OK' if ok else 'ERRO'}] token de '{args[1]}' {'revogado' if ok else 'nao encontrado'}")
        return 0 if ok else 1

    dispositivo = args[0] if args else "iPhone"
    for ip in ("127.0.0.1", "::1"):
        if not auth.is_ip_allowlisted(ip):
            auth.add_to_allowlist(ip, "o proprio PC")

    token = auth.generate_token(dispositivo)
    SAIDA.mkdir(parents=True, exist_ok=True)
    os.chmod(SAIDA.parent, 0o700)
    arq = SAIDA / f"{dispositivo}.txt"
    arq.write_text(f"{_url_tailscale()}/?auth={token}\n", encoding="utf-8")
    os.chmod(arq, 0o600)

    print(f"  [OK] chave {'criada no .env' if criada else 'ja existia no .env'}")
    print("  [OK] PC local (127.0.0.1, ::1) liberado sem token")
    print(f"  [OK] link de acesso de '{dispositivo}' gravado em {arq}")
    if criada:
        print("  [..] reinicie para ativar: systemctl --user restart jarvis")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
