"""A Bot API that runs in the test: it records what arrives and answers as told.

A script entry per method: `(status, body)`, or one of "drop" (read the request, then close),
"silent" (read it and never answer in time) and "garbage".
"""

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.product_helpers import BOT_TOKEN, CHANNEL_ID

BOT = {"id": 123456789, "is_bot": True, "first_name": "Test bot", "username": "mavio_test_bot"}
CHAT = {"id": CHANNEL_ID, "type": "channel", "title": "Test channel", "username": "test_channel"}
ADMIN = {"status": "administrator", "can_post_messages": True}


def ok(result):
    return 200, {"ok": True, "result": result}


def refuse(status, description="Refused", **parameters):
    body = {"ok": False, "error_code": status, "description": description}
    if parameters:
        body["parameters"] = parameters
    return status, body


class Telegram:
    def __init__(self):
        self.requests = []  # (path, content type, body)
        self.script = {}
        self.url = ""
        self.next_message = 100

    def calls(self, *methods):
        return [
            (path.rsplit("/", 1)[1], body)
            for path, _, body in self.requests
            if path.rsplit("/", 1)[1] in methods
        ]

    def sent(self):
        return self.calls("sendMessage", "sendPhoto")

    def answer(self, method):
        planned = self.script.get(method)
        if isinstance(planned, list):
            planned = planned.pop(0) if planned else None
        if planned is not None:
            return planned
        if method == "getMe":
            return ok(BOT)
        if method == "getChat":
            return ok(CHAT)
        if method == "getChatMember":
            return ok(ADMIN)
        self.next_message += 1
        return ok({"message_id": self.next_message})


@contextmanager
def serve():
    fake = Telegram()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            fake.requests.append((self.path, self.headers["Content-Type"], body))
            planned = fake.answer(self.path.rsplit("/", 1)[1])
            if planned == "drop":
                self.close_connection = True
                return
            if planned == "silent":
                time.sleep(1)
                self.close_connection = True
                return
            if planned == "garbage":
                status, raw = 200, b"<html>not json"
            else:
                status, raw = planned[0], json.dumps(planned[1]).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


assert BOT_TOKEN.startswith(f"{BOT['id']}:")
