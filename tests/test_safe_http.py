"""The protection against server-side request forgery. No test here reaches the internet."""

import gzip
import ssl
import time
import zlib
from datetime import UTC, datetime, timedelta

import httpcore
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from apps.core import robots, safe_http
from apps.core.safe_http import Fetcher, FetchError, is_public, parse_url
from tests.local_site import serve


@pytest.fixture
def site():
    with serve() as running:
        yield running


def code_of(call):
    with pytest.raises(FetchError) as error:
        call()
    return error.value.code


def fetch(site, path="/", **policy):
    return Fetcher(site.policy(**policy)).fetch(site.url(path))


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.8.9.1", "0.0.0.0", "10.0.0.1", "172.16.5.4", "192.168.1.1",  # noqa: S104
        "169.254.169.254", "100.64.0.1", "100.100.100.200", "224.0.0.1", "239.255.255.250",
        "240.0.0.1", "255.255.255.255", "192.0.2.1", "198.18.0.1", "192.88.99.1",
        "168.63.129.16", "::1", "::", "fe80::1", "fc00::1", "fd00:ec2::254", "ff02::1",
        "::ffff:127.0.0.1", "::ffff:169.254.169.254", "::127.0.0.1", "64:ff9b::a9fe:a9fe",
        "64:ff9b::7f00:1", "64:ff9b:1::1", "2002:7f00:1::", "2002:a9fe:a9fe::1",
        "2001:db8::1", "2001::1", "not-an-address",
    ],
)  # fmt: skip
def test_addresses_that_are_refused(address):
    assert not is_public(address)


@pytest.mark.parametrize(
    "address",
    ["93.184.216.34", "8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"],
)
def test_public_addresses(address):
    assert is_public(address)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com", "file:///etc/passwd", "gopher://example.com", "example.com",
        "http://", "http://user@example.com", "http://user:pw@example.com",
        "http://@example.com", "http://example.com:8080", "http://example.com:22",
        "http://127.0.0.1:5433", "https://example.com:99999", "http://exa mple.com",
        "http://example.com\\@127.0.0.1", "http://example.com/\r\nX: y", "http://[fe80::1%25en0]/",
        "http://a..b/", "http://exa<mple.com/", "http://example.com/" + "a" * 2000,
    ],
)  # fmt: skip
def test_urls_that_are_refused(url):
    assert code_of(lambda: parse_url(url)) == "url_not_allowed"


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:10.0.0.1]/",
        "http://10.1.2.3/",
    ],
)
def test_literal_addresses_are_refused_before_connecting(url):
    assert code_of(lambda: parse_url(url)) == "blocked_address"


def test_normalisation():
    target = parse_url("HTTP://Bücher.Example.:80/a b".replace(" ", "%20") + "?q=é#part")
    assert target.host == "xn--bcher-kva.example"
    assert target.url == "http://xn--bcher-kva.example/a%20b?q=%C3%A9"


@pytest.mark.parametrize(
    "url", ["http://localhost/", "http://2130706433/", "http://127.1/", "http://0x7f000001/"]
)
def test_names_that_resolve_to_loopback_are_refused(url):
    assert code_of(lambda: Fetcher().fetch(url)) == "blocked_address"


def test_one_private_address_among_public_ones_refuses(site):
    resolve = lambda host, port: ["93.184.216.34", "10.0.0.1"]  # noqa: E731
    assert code_of(lambda: fetch(site, resolve=resolve)) == "blocked_address"
    assert site.requests == []


def test_the_checked_address_is_the_one_connected_to(site, monkeypatch):
    """A name that changes its answer after the check cannot redirect the connection."""
    answers = [["127.0.0.1"], ["10.0.0.1"]]
    connected = []
    original = httpcore.SyncBackend.connect_tcp

    def connect(self, host, *args, **kwargs):
        connected.append(host)
        return original(self, host, *args, **kwargs)

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", connect)
    site.page("/", "hello", content_type="text/plain")
    policy = site.policy(resolve=lambda host, port: answers.pop(0))
    fetcher = Fetcher(policy)
    fetcher._robots_text = lambda target: ""
    assert fetcher.fetch(site.url()).body == b"hello"
    assert connected == ["127.0.0.1"] and answers == [["10.0.0.1"]]
    assert site.requests[0][1]["Host"] == f"site.test:{site.port}"


def test_the_request_is_honest_and_ignores_proxies(site, monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    site.page("/", "ok", headers={"Set-Cookie": "a=b"})
    site.page("/two", "ok")
    fetcher = Fetcher(site.policy())
    fetcher.fetch(site.url("/"))
    fetcher.fetch(site.url("/two"))
    for _, headers in site.requests:
        assert headers["User-Agent"] == "MavioBot/1.0"
        assert "Cookie" not in headers and "Authorization" not in headers


@pytest.mark.parametrize(
    ("location", "code"),
    [
        ("http://127.0.0.1:5433/", "url_not_allowed"),
        ("http://169.254.169.254/", "blocked_address"),
        ("http://[::1]/", "blocked_address"),
        ("file:///etc/passwd", "url_not_allowed"),
        ("http://user:pw@site.test/", "url_not_allowed"),
        ("http://unknown.invalid/", "dns_failure"),
    ],
)
def test_every_redirect_hop_is_checked(site, location, code):
    site.redirect("/", location)
    assert code_of(lambda: fetch(site)) == code


def test_redirects(site):
    for number in range(5):
        site.redirect(f"/{number}", f"/{number + 1}")
    site.page("/5", "end")
    assert fetch(site, "/0").url.endswith("/5")
    site.redirect("/5", "/6")
    assert code_of(lambda: fetch(site, "/0")) == "too_many_redirects"
    site.redirect("/away", site.url("/5", host="other.test"))
    fetcher = Fetcher(site.policy())
    assert code_of(lambda: fetcher.fetch(site.url("/away"), same_host="site.test")) == (
        "redirected_off_site"
    )


def _certificate(tmp_path, name):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    path = tmp_path / "site.pem"
    path.write_bytes(
        pem
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(path)
    client = ssl.create_default_context(cadata=pem.decode())
    return server, client


def test_tls_names_and_verifies_the_host(tmp_path):
    server_context, client_context = _certificate(tmp_path, "site.test")
    names = []
    server_context.sni_callback = lambda sock, name, context: names.append(name)
    with serve(server_context) as site:
        site.page("/", "secure")
        assert fetch(site, ssl_context=client_context).body == b"secure"
        assert "site.test" in names
        # The same server under a name its certificate does not carry.
        fetcher = Fetcher(site.policy(ssl_context=client_context))
        assert code_of(lambda: fetcher.fetch(site.url(host="other.test"))) == "tls_error"
        # An untrusted certificate.
        fetcher = Fetcher(site.policy())
        fetcher._robots_text = lambda target: ""
        assert code_of(lambda: fetcher.fetch(site.url())) == "tls_error"


def test_https_does_not_redirect_to_http(tmp_path):
    server_context, client_context = _certificate(tmp_path, "site.test")
    with serve(server_context) as site:
        site.redirect("/", "http://site.test/")
        assert code_of(lambda: fetch(site, ssl_context=client_context)) == "insecure_redirect"


@pytest.mark.parametrize(
    ("status", "code"), [(401, "access_denied"), (403, "access_denied"), (500, "http_error")]
)
def test_status_codes(site, status, code):
    site.page("/", "no", status=status)
    with pytest.raises(FetchError) as error:
        fetch(site)
    assert (error.value.code, error.value.http_status) == (code, status)


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", "application/json", ""])
def test_only_html_and_text(site, content_type):
    site.page("/", "x", content_type=content_type)
    assert code_of(lambda: fetch(site)) == "unsupported_content"


@pytest.mark.parametrize(
    ("encoding", "compress"), [("gzip", gzip.compress), ("deflate", zlib.compress)]
)
def test_the_size_limit_counts_decompressed_bytes(site, encoding, compress):
    headers = {"Content-Encoding": encoding}
    site.page("/", compress(b"a" * safe_http.MAX_BODY), headers=headers)
    assert len(fetch(site).body) == safe_http.MAX_BODY
    bomb = compress(b"a" * (safe_http.MAX_BODY * 20))
    assert len(bomb) < safe_http.MAX_BODY / 20
    site.page("/", bomb, headers=headers)
    assert code_of(lambda: fetch(site)) == "too_large"


def test_the_size_limit_and_broken_encodings(site):
    site.page("/", b"a" * (safe_http.MAX_BODY + 1))
    assert code_of(lambda: fetch(site)) == "too_large"
    site.page("/", b"not gzip", headers={"Content-Encoding": "gzip"})
    assert code_of(lambda: fetch(site)) == "unsupported_content"
    site.page("/", gzip.compress(b"abc")[:-6], headers={"Content-Encoding": "gzip"})
    assert code_of(lambda: fetch(site)) == "connection_failed"
    site.page("/", b"x", headers={"Content-Encoding": "br"})
    assert code_of(lambda: fetch(site)) == "unsupported_content"


def test_the_whole_fetch_has_a_time_limit(site):
    site.page("/", "late", delay=5)
    site.page("/robots.txt", status=404)
    started = time.monotonic()
    assert code_of(lambda: fetch(site, fetch_timeout=0.3)) == "timeout"
    assert time.monotonic() - started < 3


def test_pause_between_requests_to_one_host(site):
    site.page("/", "ok")
    started = time.monotonic()
    fetch(site, delay=0.2)  # robots.txt, then the page
    assert time.monotonic() - started >= 0.2


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (401, "robots_disallowed"),
        (403, "robots_disallowed"),
        (404, None),
        (410, None),
        (429, "robots_unavailable"),
        (500, "robots_unavailable"),
    ],
)
def test_robots_status(site, status, outcome):
    site.page("/", "ok")
    site.page("/robots.txt", status=status)
    if outcome is None:
        assert fetch(site).body == b"ok"
    else:
        assert code_of(lambda: fetch(site)) == outcome
        assert "/" not in site.paths()


def test_robots_rules_apply_to_every_hop_and_are_cached(site):
    site.page("/robots.txt", "User-agent: *\nDisallow: /private", content_type="text/plain")
    site.page("/private", "secret")
    site.page("/public", "ok")
    site.redirect("/hop", "/private")
    assert code_of(lambda: fetch(site, "/private")) == "robots_disallowed"
    assert code_of(lambda: fetch(site, "/hop")) == "robots_disallowed"
    assert fetch(site, "/public").body == b"ok"
    assert site.paths().count("/robots.txt") == 1 and "/private" not in site.paths()


@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        ("", "/a", True),
        ("User-agent: *\nDisallow: /", "/a", False),
        ("User-agent: *\nDisallow:", "/a", True),
        ("User-agent: MavioBot\nDisallow: /a\nUser-agent: *\nDisallow: /", "/b", True),
        ("User-agent: a\nUser-agent: maviobot\nDisallow: /x", "/x", False),
        ("User-agent: *\nDisallow: /a\nAllow: /a/b", "/a/b", True),
        ("User-agent: *\nDisallow: /*.php$", "/x/y.php", False),
        ("User-agent: *\nDisallow: /*.php$", "/x/y.php?z=1", True),
        ("User-agent: *\nDisallow: /a*b*c", "/a-b-c", False),
        ("User-agent: *\nDisallow: /a*b*c", "/a-c-b", True),
        ("User-agent: *\nDisallow: /exact$", "/exactly", True),
        ("User-agent: *\nDisallow: /?q=", "/?q=1", False),
    ],
)
def test_robots_matching(rules, path, allowed):
    assert robots.is_allowed(rules, "MavioBot", path) is allowed
