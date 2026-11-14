"""Model API keys.

The admin types the key in Admin → Models. It is stored encrypted (Fernet: AES-128-CBC with an HMAC-SHA256
tag) under a key derived from the app secret (JWT_SECRET), never returned by the API, and decrypted only
to call the provider. Changing JWT_SECRET makes the stored keys unreadable: they have to be entered again.

A model without a stored key still reads an environment variable (its api_key_env, or the provider's usual
one), so a deployment that already sets keys in the environment keeps working.
"""
from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config import get_config
from ..enums import CLOUD_PROVIDERS, PROVIDER_PRESETS

# The variable read when nothing is stored and the row names no api_key_env of its own.
# Cloud providers need a key; a local vLLM server only when it was started with --api-key.
DEFAULT_KEY_ENV: dict[str, str] = {"anthropic": "ANTHROPIC_API_KEY", **{p: env for p, (_url, env) in PROVIDER_PRESETS.items()}}

_HKDF_INFO = b"zain-support-pipeline/model-api-keys/v1"
# Keys shorter than this get no hint: four characters of a short key are too much of it.
_HINT_MIN_LENGTH = 12


@lru_cache
def _fernet(secret: str) -> Fernet:
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO).derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_api_key(key: str) -> str:
    return _fernet(get_config().jwt_secret).encrypt(key.encode()).decode("ascii")


def decrypt_api_key(token: str) -> str | None:
    """The key, or None when it was encrypted under another secret or the stored value is damaged."""
    try:
        return _fernet(get_config().jwt_secret).decrypt(token.encode("ascii")).decode()
    except (InvalidToken, ValueError):
        return None


def key_hint(key: str) -> str | None:
    """The last four characters, so the admin can tell which key is saved."""
    return key[-4:] if len(key) >= _HINT_MIN_LENGTH else None


@dataclass(frozen=True)
class ResolvedKey:
    """The key a model calls its provider with, where it came from, and why there is none."""

    value: str | None = field(default=None, repr=False)
    source: Literal["stored", "env"] | None = None
    hint: str | None = None
    problem: str | None = None  # set when the provider needs a key and there is no usable one


def resolve_api_key(row: Any) -> ResolvedKey:
    """The stored key first, then the environment variable."""
    env = row.api_key_env or DEFAULT_KEY_ENV.get(row.provider)
    stored = getattr(row, "api_key_encrypted", None)
    value = decrypt_api_key(stored) if stored else None
    if value:
        return ResolvedKey(value=value, source="stored", hint=key_hint(value))
    from_env = os.environ.get(env) if env else None
    if from_env:
        return ResolvedKey(value=from_env, source="env")
    problem = None
    if stored:
        problem = f"The saved API key for '{row.name}' can't be read (was JWT_SECRET changed?). Enter it again in Admin → Models."
    elif row.provider in CLOUD_PROVIDERS or row.api_key_env:
        problem = f"'{row.name}' has no API key. Add it in Admin → Models."
    return ResolvedKey(problem=problem)
