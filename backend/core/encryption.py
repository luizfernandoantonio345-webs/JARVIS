"""
Encryption module for sensitive data in Sexta-Feira.
Provides EncryptedString for API keys, tokens, and passwords.
"""
import os
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken


class EncryptionError(Exception):
    """Raised when encryption/decryption fails."""
    pass


class EncryptedString:
    """
    Secure wrapper for sensitive strings (API keys, tokens, passwords).
    Encrypts at rest, decrypts on demand.
    """

    _cipher: Optional[Fernet] = None
    _key_env_var = "JARVIS_ENCRYPTION_KEY"

    @classmethod
    def initialize(cls, key: Optional[str] = None) -> None:
        """
        Initialize cipher with encryption key.

        Args:
            key: Encryption key (URL-safe base64). If None, tries to load from env.
        """
        if key is None:
            key = os.environ.get(cls._key_env_var)

        if key is None:
            # Generate new key
            key = Fernet.generate_key().decode()
            print(f"Generated new encryption key. Set {cls._key_env_var}={key}")

        try:
            cls._cipher = Fernet(key if isinstance(key, bytes) else key.encode())
        except Exception as e:
            raise EncryptionError(f"Failed to initialize cipher: {e}")

    @classmethod
    def get_cipher(cls) -> Fernet:
        """Get or initialize cipher."""
        if cls._cipher is None:
            cls.initialize()
        return cls._cipher

    @classmethod
    def generate_key(cls) -> str:
        """Generate a new encryption key."""
        return Fernet.generate_key().decode()

    def __init__(self, plaintext: str):
        """
        Create encrypted string.

        Args:
            plaintext: The sensitive string to encrypt
        """
        if not plaintext:
            raise EncryptionError("Cannot encrypt empty string")

        try:
            cipher = self.get_cipher()
            self._encrypted = cipher.encrypt(plaintext.encode()).decode()
        except Exception as e:
            raise EncryptionError(f"Encryption failed: {e}")

    def decrypt(self) -> str:
        """
        Decrypt and return the original string.

        Returns:
            The decrypted plaintext
        """
        try:
            cipher = self.get_cipher()
            return cipher.decrypt(self._encrypted.encode()).decode()
        except InvalidToken:
            raise EncryptionError("Decryption failed: invalid token/corrupted data")
        except Exception as e:
            raise EncryptionError(f"Decryption failed: {e}")

    def __str__(self) -> str:
        """Return last 4 chars for logging (safe display)."""
        return f"***{self.decrypt()[-4:]}"

    def __repr__(self) -> str:
        """Return masked representation."""
        return f"EncryptedString(***)"

    def __eq__(self, other: object) -> bool:
        """Compare decrypted values."""
        if not isinstance(other, EncryptedString):
            return False
        try:
            return self.decrypt() == other.decrypt()
        except EncryptionError:
            return False
