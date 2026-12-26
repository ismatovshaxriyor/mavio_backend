"""The only way the server fetches a URL given by a user.

Every request, including every redirect hop, is resolved here, refused unless every address is
globally routable, and then connected to exactly one of the checked addresses. TLS still names
and verifies the host. Proxy environment variables are never read and no cookies are kept.

The protection has no setting. Tests pass their own `Policy` to reach a local server.
"""

import socket
import ssl
import threading
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import quote, urljoin, urlsplit

import httpcore
from django.core.cache import cache

from apps.core import robots

USER_AGENT = "MavioBot/1.0"
ROBOTS_AGENT = "MavioBot"
MAX_URL_LENGTH = 2000
MAX_REDIRECTS = 5
MAX_BODY = 2 * 1024 * 1024
MAX_ROBOTS = 500 * 1024
MAX_ADDRESSES = 3
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
FETCH_TIMEOUT = 20.0
ROBOTS_CACHE_SECONDS = 600
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")

_NAT64 = ip_network("64:ff9b::/96")
_GLOBAL_UNICAST = ip_network("2000::/3")
# Globally routable on paper, but not a public website: 6to4 relays and Azure's host service.
_REFUSED_V4 = (ip_network("192.88.99.0/24"), ip_network("168.63.129.16/32"))

MESSAGES = {
    "url_not_allowed": "This address cannot be read.",
    "blocked_address": "This address points to a private or reserved network.",
    "dns_failure": "The host name could not be resolved.",
    "connection_failed": "The server could not be reached.",
    "tls_error": "The server's certificate could not be verified.",
    "timeout": "The server took too long to answer.",
    "access_denied": "The server refused access (401 or 403).",
    "http_error": "The server answered with an error.",
    "unsupported_content": "The page is not HTML or plain text.",
    "too_large": "The page is too large.",
    "too_many_redirects": "Too many redirects.",
    "insecure_redirect": "The page redirects from https to http.",
    "redirected_off_site": "The page redirects to another site.",
    "robots_disallowed": "The site's robots.txt does not allow reading this page.",
    "robots_unavailable": "The site's robots.txt could not be read. Try again later.",
}
UNREACHABLE = (
    "blocked_address",
    "connection_failed",
    "dns_failure",
    "timeout",
    "tls_error",
    "url_not_allowed",
)


class FetchError(Exception):
    def __init__(self, code: str, http_status: int | None = None):
        super().__init__(code)
        self.code = code
        self.http_status = http_status


def is_public(address: str) -> bool:
    """Whether an IP address is a globally routable host, looking inside embedding forms."""
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if ip in _NAT64:
            embedded = IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            return is_public(str(embedded))
        if ip not in _GLOBAL_UNICAST:
            return False
    elif any(ip in network for network in _REFUSED_V4):
        return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _system_resolve(host: str, port: int) -> list[str]:
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(entry[4][0] for entry in found))


@dataclass(frozen=True)
class Policy:
    resolve: Callable[[str, int], list[str]] = _system_resolve
    allow: Callable[[str], bool] = is_public
    ports: frozenset[int] = frozenset({80, 443})
    ssl_context: ssl.SSLContext | None = None
    delay: float = 0.5
    fetch_timeout: float = FETCH_TIMEOUT


DEFAULT_POLICY = Policy()


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    path: str  # percent-encoded, with the query

    @property
    def origin(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default = 443 if self.scheme == "https" else 80
        return f"{self.scheme}://{host}" + ("" if self.port == default else f":{self.port}")

    @property
    def url(self) -> str:
        return self.origin + self.path


def parse_url(url: str, policy: Policy | None = None) -> Target:
    """Normalise a URL and apply every rule that needs no network."""
    policy = policy or DEFAULT_POLICY
    refused = FetchError("url_not_allowed")
    if len(url) > MAX_URL_LENGTH or "\\" in url or any(c <= " " or c == "\x7f" for c in url):
        raise refused
    try:
        parts = urlsplit(url)
        port = parts.port
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        raise refused from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or "@" in parts.netloc or not host or "%" in host:
        raise refused
    port = port if port is not None else (443 if scheme == "https" else 80)
    if port not in policy.ports:
        raise refused
    literal = None
    try:
        literal = ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise refused from None
        if not all(c.isalnum() or c in "-._" for c in host):
            raise refused from None
    if literal is not None:
        host = str(literal)
        if not policy.allow(host):
            raise FetchError("blocked_address")
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += "?" + quote(parts.query, safe="/?%:@!$&'()*+,;=-._~")
    return Target(scheme, host, port, path)


class _DeadlineStream(httpcore.NetworkStream):
    """Caps every socket operation by what is left of the whole fetch."""

    def __init__(self, stream, deadline):
        self._stream = stream
        self._deadline = deadline

    def _timeout(self, timeout, error):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise error("deadline")
        return remaining if timeout is None else min(timeout, remaining)

    def read(self, max_bytes, timeout=None):
        return self._stream.read(max_bytes, self._timeout(timeout, httpcore.ReadTimeout))

    def write(self, buffer, timeout=None):
        self._stream.write(buffer, self._timeout(timeout, httpcore.WriteTimeout))

    def close(self):
        self._stream.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        timeout = self._timeout(timeout, httpcore.ConnectTimeout)
        stream = self._stream.start_tls(ssl_context, server_hostname, timeout)
        return _DeadlineStream(stream, self._deadline)

    def get_extra_info(self, info):
        return self._stream.get_extra_info(info)


class _PinnedBackend(httpcore.SyncBackend):
    """Resolves, checks, and connects to the checked address, so DNS cannot change in between."""

    def __init__(self, policy, deadline):
        self._policy = policy
        self._deadline = deadline

    def _remaining(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("timeout")
        return remaining

    def _resolve(self, host, port):
        outcome = []

        def look_up():
            try:
                outcome.append(self._policy.resolve(host, port))
            except (OSError, UnicodeError):
                outcome.append([])

        # getaddrinfo takes no timeout of its own.
        thread = threading.Thread(target=look_up, daemon=True)
        thread.start()
        thread.join(min(CONNECT_TIMEOUT, self._remaining()))
        if not outcome or not outcome[0]:
            raise FetchError("dns_failure")
        return outcome[0]

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        addresses = self._resolve(host, port)
        if not all(self._policy.allow(address) for address in addresses):
            raise FetchError("blocked_address")
        error = None
        for address in addresses[:MAX_ADDRESSES]:
            try:
                stream = super().connect_tcp(
                    address, port, min(CONNECT_TIMEOUT, self._remaining()), None, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
            else:
                return _DeadlineStream(stream, self._deadline)
        raise error

    def connect_unix_socket(self, *args, **kwargs):
        raise FetchError("url_not_allowed")


@dataclass
class Response:
    url: str
    status: int
    content_type: str
    charset: str | None
    body: bytes
    location: str | None = None


def _header(response, name) -> str:
    for key, value in response.headers:
        if key.lower() == name:
            return value.decode("latin-1").strip()
    return ""


def _read_body(response, limit, truncate) -> bytes:
    """The decompressed body, never holding much more than `limit` bytes."""
    encoding = _header(response, b"content-encoding").lower()
    if encoding in ("", "identity"):
        decompressor = None
    elif encoding in ("gzip", "x-gzip", "deflate"):
        decompressor = zlib.decompressobj(47)  # gzip or zlib header
    else:
        raise FetchError("unsupported_content")
    body = bytearray()
    received = 0
    for chunk in response.iter_stream():
        received += len(chunk)
        if decompressor is None:
            body += chunk
        else:
            while chunk and len(body) <= limit and not decompressor.eof:
                try:
                    body += decompressor.decompress(chunk, limit + 1 - len(body))
                except zlib.error:
                    raise FetchError("unsupported_content") from None
                chunk = decompressor.unconsumed_tail
        if len(body) > limit or received > limit:
            if truncate:
                return bytes(body[:limit])
            raise FetchError("too_large")
    if decompressor is not None and not decompressor.eof:
        raise FetchError("connection_failed")
    return bytes(body)


class Fetcher:
    """One per sync: requests run one after another, with a pause between those to one host."""

    def __init__(self, policy: Policy | None = None):
        self.policy = policy or DEFAULT_POLICY
        self._last_request: dict[str, float] = {}

    def _send(self, target: Target, deadline, *, limit: int, any_type: bool) -> Response:
        wait = self._last_request.get(target.host, 0) + self.policy.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        if time.monotonic() >= deadline:
            raise FetchError("timeout")
        host = f"[{target.host}]" if ":" in target.host else target.host
        headers = [
            (b"Host", target.origin.partition("://")[2].encode()),
            (b"User-Agent", USER_AGENT.encode()),
            (b"Accept", b"text/html,application/xhtml+xml,text/plain;q=0.9"),
            (b"Accept-Encoding", b"gzip, deflate"),
            (b"Connection", b"close"),
        ]
        url = httpcore.URL(
            scheme=target.scheme.encode(),
            host=host.strip("[]").encode(),
            port=target.port,
            target=target.path.encode(),
        )
        timeouts = {
            "connect": CONNECT_TIMEOUT,
            "read": READ_TIMEOUT,
            "write": CONNECT_TIMEOUT,
            "pool": CONNECT_TIMEOUT,
        }
        try:
            with httpcore.ConnectionPool(
                ssl_context=self.policy.ssl_context,
                network_backend=_PinnedBackend(self.policy, deadline),
                retries=0,
            ) as pool:
                with pool.stream(
                    "GET", url, headers=headers, extensions={"timeout": timeouts}
                ) as response:
                    return self._receive(target, response, limit=limit, any_type=any_type)
        except httpcore.TimeoutException:
            raise FetchError("timeout") from None
        except httpcore.ConnectError as exc:
            code = "tls_error" if "CERTIFICATE" in str(exc) else "connection_failed"
            raise FetchError(code) from None
        except (httpcore.NetworkError, httpcore.ProtocolError):
            raise FetchError("connection_failed") from None
        finally:
            self._last_request[target.host] = time.monotonic()

    def _receive(self, target, response, *, limit, any_type) -> Response:
        status = response.status
        if status in (301, 302, 303, 307, 308):
            location = _header(response, b"location")
            if not location:
                raise FetchError("http_error", status)
            return Response(target.url, status, "", None, b"", location)
        if status in (401, 403):
            raise FetchError("access_denied", status)
        if status != 200:
            raise FetchError("http_error", status)
        content_type, _, parameters = _header(response, b"content-type").partition(";")
        content_type = content_type.strip().lower()
        if not any_type and content_type not in TEXT_TYPES:
            raise FetchError("unsupported_content", status)
        charset = None
        for parameter in parameters.split(";"):
            name, _, value = parameter.partition("=")
            if name.strip().lower() == "charset":
                charset = value.strip().strip("\"'") or None
        body = _read_body(response, limit, truncate=any_type)
        return Response(target.url, status, content_type, charset, body)

    def _follow(self, url, *, limit, any_type, check_robots, same_host) -> Response:
        target = parse_url(url, self.policy)
        # One limit for the page with all its redirects.
        deadline = time.monotonic() + self.policy.fetch_timeout
        for _ in range(MAX_REDIRECTS + 1):
            if same_host and target.host != same_host:
                raise FetchError("redirected_off_site")
            if check_robots:
                self._check_robots(target)
            response = self._send(target, deadline, limit=limit, any_type=any_type)
            if response.location is None:
                return response
            try:
                url = urljoin(target.url, response.location)
            except ValueError:
                raise FetchError("url_not_allowed") from None
            following = parse_url(url, self.policy)
            if target.scheme == "https" and following.scheme == "http":
                raise FetchError("insecure_redirect")
            target = following
        raise FetchError("too_many_redirects")

    def _robots_text(self, target) -> str | None:
        """The rules of the origin; None means everything is disallowed."""
        key = f"robots:{target.origin}"
        cached = cache.get(key)
        if cached is not None:
            return cached[0]
        try:
            response = self._follow(
                f"{target.origin}/robots.txt",
                limit=MAX_ROBOTS,
                any_type=True,
                check_robots=False,
                same_host=None,
            )
            text = response.body.decode("utf-8", "replace")
        except FetchError as error:
            if error.code == "access_denied":
                text = None
            elif error.http_status and 400 <= error.http_status < 500 and error.http_status != 429:
                text = ""
            elif error.code in UNREACHABLE:
                raise  # the site itself cannot be read; say why
            else:
                raise FetchError("robots_unavailable", error.http_status) from None
        cache.set(key, (text,), ROBOTS_CACHE_SECONDS)
        return text

    def _check_robots(self, target):
        text = self._robots_text(target)
        if text is None or not robots.is_allowed(text, ROBOTS_AGENT, target.path):
            raise FetchError("robots_disallowed")

    def fetch(self, url: str, *, same_host: str | None = None) -> Response:
        """An HTML or plain text page. With `same_host`, redirects may not leave that host."""
        return self._follow(
            url, limit=MAX_BODY, any_type=False, check_robots=True, same_host=same_host
        )
