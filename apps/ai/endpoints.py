"""Which `base_url` an OpenAI-compatible service may have.

Only an administrator enters one. It must be https on a public address, checked when saved and
again before every use; TLS verification of the host name then keeps a changed DNS answer from
receiving the key. Local servers are listed one by one in `AI_ALLOWED_LOCAL_BASE_URLS`.
"""

from urllib.parse import urlsplit

from django.conf import settings

from apps.core import safe_http

POLICY = safe_http.Policy(ports=frozenset(range(1, 65536)))


def is_allowed_base_url(url: str) -> bool:
    if url in settings.AI_ALLOWED_LOCAL_BASE_URLS:
        return True
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.query or parts.fragment:
        return False
    try:
        target = safe_http.parse_url(url, POLICY)
        addresses = POLICY.resolve(target.host, target.port)
    except (safe_http.FetchError, OSError, UnicodeError):
        return False
    return bool(addresses) and all(POLICY.allow(address) for address in addresses)
