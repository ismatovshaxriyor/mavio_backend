"""The client's address, believing X-Forwarded-For only as far as our own proxies wrote it."""

from ipaddress import ip_address

from django.conf import settings


def _parse(value):
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def _is_trusted(address):
    return any(address in network for network in settings.TRUSTED_PROXIES)


def client_ip(request) -> str:
    remote = request.META.get("REMOTE_ADDR", "")
    current = _parse(remote)
    if current is None or not _is_trusted(current):
        return remote
    # Each proxy appends the address it saw, so read from the right.
    for hop in reversed(request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")):
        address = _parse(hop)
        if address is None:
            break
        current = address
        if not _is_trusted(address):
            break
    return str(current)


def client_ip_or_none(request) -> str | None:
    """For database columns: None when the address is missing or not an IP."""
    address = client_ip(request)
    return address if _parse(address) else None
