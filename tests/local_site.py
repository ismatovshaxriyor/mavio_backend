"""A web server on localhost and the only Policy that can reach it."""

import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from apps.core import safe_http


class Site:
    def __init__(self):
        self.pages: dict[str, tuple] = {}
        self.requests: list[tuple[str, dict]] = []
        self.port = 0
        self.scheme = "http"
        self.host = "site.test"

    def page(self, path, body="", status=200, content_type="text/html", headers=None, delay=0):
        body = body.encode() if isinstance(body, str) else body
        headers = {"Content-Type": content_type, **(headers or {})}
        self.pages[path] = (status, headers, body, delay)

    def redirect(self, path, location, status=302):
        self.page(path, status=status, headers={"Location": location})

    def url(self, path="/", host=None):
        return f"{self.scheme}://{host or self.host}:{self.port}{path}"

    def paths(self):
        return [path for path, _ in self.requests]

    def policy(self, **changes):
        """Names under .test lead to this server; 127.0.0.1 is allowed for it alone."""

        def resolve(host, port):
            if host.endswith(".test"):
                return ["127.0.0.1"]
            raise OSError("unknown host")

        values = {
            "resolve": resolve,
            "allow": lambda address: address == "127.0.0.1" or safe_http.is_public(address),
            "ports": frozenset({80, 443, self.port}),
            "delay": 0,
        }
        return safe_http.Policy(**{**values, **changes})


@contextmanager
def serve(tls_context=None):
    site = Site()
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            site.requests.append((self.path, dict(self.headers)))
            status, headers, body, delay = site.pages.get(self.path, (404, {}, b"", 0))
            if stop.wait(delay):
                return
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass  # the client stopped reading, as it should for a large body

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.handle_error = lambda request, address: None
    if tls_context:
        server.socket = tls_context.wrap_socket(server.socket, server_side=True)
        site.scheme = "https"
    site.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield site
    finally:
        stop.set()
        server.shutdown()
        server.server_close()
