"""
Modo Dono — elevação de privilégio do dono da Sexta-Feira.

O dono manda. Quando uma ação é travada (WAF do chat, controle do PC,
bancada de pentest, ações do SAFE_MODE), a Sexta-Feira pede a senha de autorização;
o dono responde (falando ou no chat) e a Sexta-Feira libera por uma janela de tempo.

Segurança:
  - a senha NUNCA é guardada em texto: só o hash scrypt (sal aleatório);
  - verificação em tempo constante (compare_digest);
  - arquivo do hash com permissão 600, fora do git (~/.config/jarvis/);
  - a elevação é em memória e expira sozinha (JARVIS_OWNER_ELEVATION_MIN).

Trocar a senha depois (recomendado, pois a primeira passou pelo chat):
    .venv/bin/python -m security.owner  (pede a nova senha, sem eco)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("jarvis.owner")

CHALLENGE = "PARA ACESSAR ISSO PRECISO DA SENHA DE AUTORIZAÇÃO, SENHOR."

_N, _R, _P, _DKLEN = 2**15, 8, 1, 32   # parâmetros scrypt (fortes para uso local)
_MAXMEM = 128 * _N * _R * _P * 2       # folga p/ o limite do OpenSSL (~67 MB)
_elevated_until: float = 0.0
_fonte: str = ""                        # como foi elevado (log/diagnóstico)


def _hash_file() -> Path:
    p = os.environ.get("JARVIS_OWNER_HASH_FILE")
    if p:
        return Path(p)
    return Path.home() / ".config" / "jarvis" / "owner.hash"


def _janela_s() -> int:
    try:
        return max(60, int(float(os.environ.get("JARVIS_OWNER_ELEVATION_MIN", "30")) * 60))
    except ValueError:
        return 1800


def set_passphrase(plain: str) -> None:
    """Grava o hash scrypt da senha (sal novo). Sobrescreve a anterior."""
    if not plain or len(plain) < 4:
        raise ValueError("senha muito curta")
    salt = os.urandom(16)
    dk = hashlib.scrypt(plain.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN, maxmem=_MAXMEM)
    dados = {"v": 1, "salt": salt.hex(), "hash": dk.hex(), "n": _N, "r": _R, "p": _P}
    f = _hash_file()
    f.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(dados, fh)
    log.info("[DONO] senha de autorização atualizada")


def is_configured() -> bool:
    return _hash_file().exists()


def verify(plain: str) -> bool:
    """True se a senha confere. Tempo constante; nunca levanta."""
    if not plain:
        return False
    try:
        dados = json.loads(_hash_file().read_text())
        salt = bytes.fromhex(dados["salt"])
        esperado = bytes.fromhex(dados["hash"])
        dk = hashlib.scrypt(plain.encode(), salt=salt, n=dados["n"], r=dados["r"],
                            p=dados["p"], dklen=len(esperado), maxmem=_MAXMEM)
        return hmac.compare_digest(dk, esperado)
    except Exception as e:
        log.debug("[DONO] verify falhou: %s", e)
        return False


def grant(fonte: str = "chat") -> int:
    """Eleva o dono pela janela configurada. Retorna os segundos concedidos."""
    global _elevated_until, _fonte
    s = _janela_s()
    _elevated_until = time.time() + s
    _fonte = fonte
    log.info("[DONO] elevação concedida por %ds (via %s)", s, fonte)
    return s


def try_authorize(texto: str, fonte: str = "chat") -> bool:
    """Se `texto` for a senha, eleva e retorna True. Para usar no fluxo do chat/voz."""
    if texto and verify(texto.strip()):
        grant(fonte)
        return True
    return False


def is_elevated() -> bool:
    return time.time() < _elevated_until


def segundos_restantes() -> int:
    return max(0, int(_elevated_until - time.time()))


def revoke() -> None:
    global _elevated_until, _fonte
    _elevated_until, _fonte = 0.0, ""
    log.info("[DONO] elevação revogada")


def status() -> dict:
    return {"configurada": is_configured(), "elevado": is_elevated(),
            "restante_s": segundos_restantes(), "fonte": _fonte}


def _cli() -> None:
    import getpass
    import sys
    s1 = getpass.getpass("Nova senha de autorização: ")
    s2 = getpass.getpass("Repita: ")
    if s1 != s2:
        sys.exit("não conferem.")
    try:
        set_passphrase(s1)
    except ValueError as e:
        sys.exit(str(e))
    print(f"ok, guardada em {_hash_file()} (600).")


if __name__ == "__main__":
    _cli()
