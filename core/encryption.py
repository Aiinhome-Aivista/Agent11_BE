"""
KYC File Encryption Helper
--------------------------
KYC documents (Aadhaar, PAN, bank statements) contain PII. We encrypt them at
rest with a key derived from the influencer's own password, so even with full
disk/database access nobody can read a document without that password.

Flow
~~~~
1. At first KYC upload (or registration), we generate a random per-user salt
   stored as `users.kyc_encryption_salt` (hex).
2. The user supplies their password as part of the upload form. We derive a
   Fernet key via PBKDF2(password, salt) and encrypt the file bytes.
3. To view a document, the admin supplies the influencer's password. The
   backend verifies it against the bcrypt hash on the user record, and only
   then derives the same key and decrypts the file in memory.

The user's plaintext password is never persisted. Encryption keys are
re-derived on demand and discarded after the request.
"""
from __future__ import annotations

import base64
import os
from typing import Tuple

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

# PBKDF2 iterations — high enough to be costly on a single attempt, low enough
# to keep upload/view latency reasonable.
_PBKDF2_ITERATIONS = 200_000


def generate_salt() -> str:
    """Return a fresh 32-byte salt as a hex string."""
    return os.urandom(32).hex()


def _derive_key(password: str, salt_hex: str) -> bytes:
    """Derive a 32-byte Fernet key from password + salt."""
    salt = bytes.fromhex(salt_hex)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    raw_key = kdf.derive(password.encode("utf-8"))
    # Fernet keys are URL-safe base64 of 32 raw bytes
    return base64.urlsafe_b64encode(raw_key)


def encrypt_bytes(plaintext: bytes, password: str, salt_hex: str) -> bytes:
    """Encrypt arbitrary bytes with a password+salt derived Fernet key."""
    key = _derive_key(password, salt_hex)
    return Fernet(key).encrypt(plaintext)


def decrypt_bytes(ciphertext: bytes, password: str, salt_hex: str) -> bytes:
    """Decrypt bytes previously produced by encrypt_bytes. Raises ValueError
    on bad password (which manifests as an InvalidToken from Fernet)."""
    key = _derive_key(password, salt_hex)
    try:
        return Fernet(key).decrypt(ciphertext)
    except InvalidToken as exc:
        raise ValueError("Decryption failed — wrong password or corrupted file") from exc


def encrypt_file(plaintext_path: str, ciphertext_path: str, password: str, salt_hex: str) -> None:
    """Read a file, encrypt the bytes, and write the encrypted blob to disk."""
    with open(plaintext_path, "rb") as f:
        data = f.read()
    enc = encrypt_bytes(data, password, salt_hex)
    with open(ciphertext_path, "wb") as f:
        f.write(enc)


def decrypt_file_to_bytes(ciphertext_path: str, password: str, salt_hex: str) -> bytes:
    """Load an encrypted file and return the decrypted bytes in memory."""
    with open(ciphertext_path, "rb") as f:
        enc = f.read()
    return decrypt_bytes(enc, password, salt_hex)
