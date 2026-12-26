"""Encryption of stored secrets. The first key in FERNET_KEYS encrypts, every key decrypts."""

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.views.decorators.debug import sensitive_variables

MASK_MIN_LENGTH = 12


class DecryptionError(Exception):
    """A stored value cannot be read with the configured keys."""


@sensitive_variables()
def _fernet() -> MultiFernet:
    try:
        return MultiFernet([Fernet(key) for key in settings.FERNET_KEYS])
    except ValueError:
        raise ImproperlyConfigured("FERNET_KEYS is empty or contains an invalid key.") from None


def _unreadable() -> DecryptionError:
    return DecryptionError("Stored value cannot be decrypted with the configured keys.")


@sensitive_variables()
def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


@sensitive_variables()
def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, UnicodeError):
        raise _unreadable() from None


@sensitive_variables()
def rotate(token: str) -> str:
    """Re-encrypt under the current first key."""
    try:
        return _fernet().rotate(token.encode()).decode()
    except (InvalidToken, UnicodeError):
        raise _unreadable() from None


@sensitive_variables()
def mask(value: str) -> str:
    """The last 4 characters for display; empty for values too short to reveal any of."""
    if len(value) < MASK_MIN_LENGTH:
        return ""
    return f"••••{value[-4:]}"
