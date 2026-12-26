from ipaddress import ip_network

import pytest
from django.test import RequestFactory

from apps.core.client_ip import client_ip


@pytest.fixture(autouse=True)
def proxies(settings):
    settings.TRUSTED_PROXIES = [ip_network("10.0.0.0/8"), ip_network("fd00::/8")]


def request(remote, forwarded=None):
    meta = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return RequestFactory().get("/", **meta)


@pytest.mark.parametrize(
    ("remote", "forwarded", "expected"),
    [
        # An untrusted peer cannot claim anything.
        ("203.0.113.5", "1.2.3.4", "203.0.113.5"),
        ("203.0.113.5", "10.0.0.1", "203.0.113.5"),
        # Behind a proxy: the right-most untrusted entry, not what the client prepended.
        ("10.0.0.2", "1.2.3.4, 198.51.100.7", "198.51.100.7"),
        ("10.0.0.2", "1.2.3.4, 198.51.100.7, 10.0.0.3", "198.51.100.7"),
        ("fd00::1", "2001:db8::9", "2001:db8::9"),
        ("::ffff:10.0.0.2", "198.51.100.7", "198.51.100.7"),
        # Nothing usable to the left of the last verified hop.
        ("10.0.0.2", None, "10.0.0.2"),
        ("10.0.0.2", "", "10.0.0.2"),
        ("10.0.0.2", "garbage", "10.0.0.2"),
        ("10.0.0.2", "1.2.3.4, garbage, 10.0.0.3", "10.0.0.3"),
        ("10.0.0.2", "10.0.0.4, 10.0.0.3", "10.0.0.4"),
        ("", "1.2.3.4", ""),
    ],
)
def test_client_ip(remote, forwarded, expected):
    assert client_ip(request(remote, forwarded)) == expected


def test_no_proxies_configured(settings):
    settings.TRUSTED_PROXIES = []
    assert client_ip(request("10.0.0.2", "1.2.3.4")) == "10.0.0.2"
