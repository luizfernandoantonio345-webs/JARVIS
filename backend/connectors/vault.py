"""
Cofre das credenciais das conexoes (FEATURE_CONNECTORS).

Usa o Fernet de core/encryption.py. A chave vem, nesta ordem:
  1. JARVIS_ENCRYPTION_KEY no .env (recomendado: o cofre fica inutil sem ela);
  2. um arquivo de chave ao lado do banco da v6 (data/v6-secret.key, modo 600),
     criado na primeira vez. data/ e *.key ja estao no .gitignore.

O core/encryption.py, sem chave no ambiente, gera uma chave descartavel e a
imprime no log: aqui isso nunca acontece, a chave e sempre resolvida antes.

Segredos nunca saem por log, API ou ferramenta: so "configurado" / "faltando".
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from core.encryption import EncryptedString, EncryptionError
from features import storage

log = logging.getLogger("jarvis.connectors.vault")
KEY_ENV = "JARVIS_ENCRYPTION_KEY"
_lock = threading.Lock()
_cipher: tuple[str, Fernet] | None = None   # (origem da chave, cifra)


class VaultError(Exception):
    """Credencial ilegivel (chave trocada ou dado corrompido)."""


def key_file() -> Path:
    return storage.db_path().parent / "v6-secret.key"


def _load_key() -> tuple[str, str]:
    env = os.getenv(KEY_ENV, "").strip()
    if env:
        return "env", env
    path = key_file()
    if path.exists():
        return str(path), path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = EncryptedString.generate_key()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    log.warning("[VAULT] chave criada em %s; para proteger de verdade, defina %s no .env", path, KEY_ENV)
    return str(path), key


def cipher() -> Fernet:
    global _cipher
    with _lock:
        origem, key = _load_key()
        if _cipher is None or _cipher[0] != origem + key[:6]:
            try:
                EncryptedString.initialize(key)   # o mesmo cofre que o core/encryption usa
                _cipher = (origem + key[:6], EncryptedString.get_cipher())
            except EncryptionError as exc:
                raise VaultError(f"chave de criptografia invalida ({KEY_ENV})") from exc
        return _cipher[1]


def key_source() -> str:
    return "env" if os.getenv(KEY_ENV, "").strip() else "arquivo"


def seal(secrets: dict[str, str]) -> str:
    clean = {k: v for k, v in secrets.items() if isinstance(v, str) and v}
    return cipher().encrypt(json.dumps(clean).encode()).decode() if clean else ""


def open_(blob: str) -> dict[str, str]:
    if not blob:
        return {}
    try:
        return json.loads(cipher().decrypt(blob.encode()).decode())
    except (InvalidToken, ValueError) as exc:
        raise VaultError("nao foi possivel abrir as credenciais (a chave mudou?)") from exc


def reset_for_tests() -> None:
    global _cipher
    _cipher = None
