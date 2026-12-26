import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

from apps.core import crypto

OLD = Fernet.generate_key().decode()
NEW = Fernet.generate_key().decode()
PLAINTEXT = "123456:telegram-token-value"


@pytest.fixture(autouse=True)
def keys(settings):
    settings.FERNET_KEYS = [OLD]
    return settings


def test_round_trip():
    token = crypto.encrypt(PLAINTEXT)
    assert PLAINTEXT not in token
    assert crypto.decrypt(token) == PLAINTEXT


def test_rotation(keys):
    old_token = crypto.encrypt(PLAINTEXT)
    keys.FERNET_KEYS = [NEW, OLD]
    assert crypto.decrypt(old_token) == PLAINTEXT
    rotated = crypto.rotate(old_token)
    fresh = crypto.encrypt(PLAINTEXT)
    keys.FERNET_KEYS = [NEW]
    assert crypto.decrypt(rotated) == PLAINTEXT
    assert crypto.decrypt(fresh) == PLAINTEXT
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old_token)


def _tampered(token):
    middle = len(token) // 2
    return token[:middle] + ("A" if token[middle] != "A" else "B") + token[middle + 1 :]


@pytest.mark.parametrize("function", [crypto.decrypt, crypto.rotate])
@pytest.mark.parametrize("make", [_tampered, lambda t: "", lambda t: "not a token", lambda t: "é"])
def test_unreadable_values_raise(function, make):
    value = make(crypto.encrypt(PLAINTEXT))
    with pytest.raises(crypto.DecryptionError) as caught:
        function(value)
    text = f"{caught.value!r} {caught.value}"
    assert PLAINTEXT not in text and OLD not in text
    assert caught.value.__suppress_context__


@pytest.mark.parametrize("bad", [[], ["not-a-key-SECRETPART"]])
def test_bad_keys_are_not_echoed(keys, bad):
    keys.FERNET_KEYS = bad
    with pytest.raises(ImproperlyConfigured) as caught:
        crypto.encrypt(PLAINTEXT)
    assert "SECRETPART" not in str(caught.value)


@pytest.mark.parametrize(
    ("value", "masked"),
    [("", ""), ("abc", ""), ("elevenchars", ""), ("twelve-chars", "••••hars")],
)
def test_mask(value, masked):
    assert crypto.mask(value) == masked
