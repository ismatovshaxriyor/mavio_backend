"""A local server that speaks each provider's wire format, and the data to route calls to it.

The shapes follow the providers' API references and the types of the installed SDKs; none of
them was recorded from a real service.
"""

import base64
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from apps.ai import services, transport
from apps.ai.models import Adapter, AIModel, Alias, ModelRoute, ProviderCredential

KEY = "test-key-0123456789abcdef"
# What every fake answer reports: 100 uncached, 40 read, 10 written (none on Gemini), 30 output.
INPUT, CACHE_READ, CACHE_WRITE, OUTPUT = 100, 40, 10, 30
MODEL_IDS = {
    "anthropic": "claude-opus-5-6",
    "openai": "gpt-6.2-sol",
    "gemini": "gemini-4-carbon",
    "openai_compatible": "local-model",
}


IMAGE_TOKENS = 1120


def _base64(data):
    """Of bytes; a str is sent as it is, to try what is not base64."""
    return data if data is None or isinstance(data, str) else base64.b64encode(data).decode()


class Reply:
    def __init__(self, body=None, *, status=200, events=None, headers=None, delay=0):
        self.body, self.status, self.events = body, status, events
        self.headers = headers or {}
        self.delay = delay
        # Keep the connection open and silent after the events.
        self.stall = 0


class Provider:
    def __init__(self):
        self.url = ""
        self.replies: list[Reply] = []
        self.requests: list[tuple[str, dict, dict]] = []

    def queue(self, *replies):
        self.replies.extend(replies)

    def bodies(self):
        return [body for _, _, body in self.requests]


@contextmanager
def serve():
    provider = Provider()
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            headers = {name.lower(): value for name, value in self.headers.items()}
            body = json.loads(self.rfile.read(length) or b"{}")
            provider.requests.append((self.path, headers, body))
            reply = provider.replies.pop(0) if provider.replies else Reply({}, status=599)
            if stop.wait(reply.delay):
                return
            try:
                self.send_response(reply.status)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                if reply.events is None:
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(reply.body).encode())
                    return
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for name, data in reply.events:
                    line = f"event: {name}\n" if name else ""
                    payload = data if isinstance(data, str) else json.dumps(data)
                    self.wfile.write(f"{line}data: {payload}\n\n".encode())
                    self.wfile.flush()
                stop.wait(reply.stall)
            except OSError:
                pass  # the client gave up

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.handle_error = lambda request, address: None
    provider.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield provider
    finally:
        stop.set()
        server.shutdown()
        server.server_close()


class Anthropic:
    name = "anthropic"
    path = "/v1/messages"
    state_marker = "signature-bytes"

    @staticmethod
    def usage(**changes):
        return {
            "input_tokens": INPUT,
            "cache_read_input_tokens": CACHE_READ,
            "cache_creation_input_tokens": CACHE_WRITE,
            "output_tokens": OUTPUT,
            **changes,
        }

    def message(
        self, blocks, stop="end_turn", *, usage=None, model="claude-opus-5-6", details=None
    ):
        """A streamed message made of `blocks`, the only way this adapter asks."""
        usage = usage or self.usage()
        start = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {**usage, "output_tokens": 1, "iterations": None},
        }
        events = [("message_start", {"type": "message_start", "message": start})]
        for index, block in enumerate(blocks):
            opening, deltas = self._block(block)
            events.append(
                (
                    "content_block_start",
                    {"type": "content_block_start", "index": index, "content_block": opening},
                )
            )
            events += [
                (
                    "content_block_delta",
                    {"type": "content_block_delta", "index": index, "delta": delta},
                )
                for delta in deltas
            ]
            events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
        delta = {"stop_reason": stop, "stop_sequence": None, "stop_details": details}
        events.append(("message_delta", {"type": "message_delta", "delta": delta, "usage": usage}))
        events.append(("message_stop", {"type": "message_stop"}))
        return Reply(events=events)

    @staticmethod
    def _block(block):
        if block["type"] == "text":
            chunks = block.get("chunks") or [block["text"]]
            return {"type": "text", "text": ""}, [
                {"type": "text_delta", "text": chunk} for chunk in chunks
            ]
        if block["type"] == "thinking":
            return {"type": "thinking", "thinking": "", "signature": ""}, [
                {"type": "thinking_delta", "thinking": block.get("thinking", "")},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        if block["type"] == "tool_use":
            return {**block, "input": {}}, [
                {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
            ]
        return block, []

    def thought(self):
        return {"type": "thinking", "thinking": "", "signature": self.state_marker}

    def broken_stream(self, chunks):
        reply = self.stream(chunks)
        reply.events = reply.events[: 2 + len(chunks)]  # no end of the block or the message
        return reply

    def model_not_found(self):
        error = {"type": "not_found_error", "message": "PROVIDER-MESSAGE"}
        return Reply({"type": "error", "error": error}, status=404)

    def out_of_credit(self):
        error = {"type": "billing_error", "message": "PROVIDER-MESSAGE"}
        return Reply({"type": "error", "error": error}, status=402)

    def spend_cap(self, code="enforced_spend_limit_reached"):
        error = {
            "type": "rate_limit_error",
            "message": "PROVIDER-MESSAGE",
            "details": {"error_code": code},
        }
        return Reply({"type": "error", "error": error}, status=429)

    def own_spend_limit(self):
        message = "You have reached your specified API usage limits. PROVIDER-MESSAGE"
        return self.error(400, message)

    def text(self, text):
        return self.message([self.thought(), {"type": "text", "text": text}])

    def stream(self, chunks):
        return self.message([{"type": "text", "chunks": chunks}])

    def tool_call(self, name, arguments):
        call = {"type": "tool_use", "id": "toolu_1", "name": name, "input": arguments}
        return self.message([self.thought(), call], "tool_use")

    def refusal(self):
        details = {"type": "refusal", "category": "bio", "explanation": "REFUSAL-EXPLANATION"}
        return self.message([{"type": "text", "text": "partial"}], "refusal", details=details)

    def truncated(self):
        return self.message([{"type": "text", "text": '{"titl'}], "max_tokens")

    def error(self, status, message="PROVIDER-MESSAGE", headers=None):
        kind = {401: "authentication_error", 429: "rate_limit_error", 500: "api_error"}
        error = {"type": kind.get(status, "invalid_request_error"), "message": message}
        return Reply({"type": "error", "error": error}, status=status, headers=headers)


class OpenAI:
    name = "openai"
    path = "/v1/responses"
    state_marker = "encrypted-reasoning"

    def image(self, data, *, details=True):
        """The Images API's answer."""
        usage = {"input_tokens": INPUT, "output_tokens": IMAGE_TOKENS + 10, "total_tokens": 1230}
        usage["input_tokens_details"] = {"image_tokens": 0, "text_tokens": INPUT}
        if details:
            usage["output_tokens_details"] = {"image_tokens": IMAGE_TOKENS, "text_tokens": 10}
        return Reply({"created": 1, "data": [{"b64_json": _base64(data)}], "usage": usage})

    def response(self, output, status="completed", **changes):
        return {
            "id": "resp_1",
            "object": "response",
            "created_at": 1,
            "model": "gpt-6.2-sol",
            "status": status,
            "output": output,
            "error": None,
            "incomplete_details": None,
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": {
                "input_tokens": INPUT + CACHE_READ + CACHE_WRITE,
                "input_tokens_details": {
                    "cached_tokens": CACHE_READ,
                    "cache_write_tokens": CACHE_WRITE,
                },
                "output_tokens": OUTPUT,
                "output_tokens_details": {"reasoning_tokens": 10},
                "total_tokens": 180,
            },
            **changes,
        }

    def reasoning(self):
        return {
            "type": "reasoning",
            "id": "rs_1",
            "summary": [],
            "encrypted_content": self.state_marker,
        }

    @staticmethod
    def message(part):
        return {
            "type": "message",
            "id": "msg_1",
            "role": "assistant",
            "status": "completed",
            "content": [part],
        }

    def output_text(self, text):
        return self.message({"type": "output_text", "text": text, "annotations": []})

    def text(self, text):
        return Reply(self.response([self.reasoning(), self.output_text(text)]))

    def stream(self, chunks):
        events = [
            (
                "response.output_text.delta",
                {
                    "type": "response.output_text.delta",
                    "item_id": "msg_1",
                    "output_index": 0,
                    "content_index": 0,
                    "delta": chunk,
                    "logprobs": [],
                    "sequence_number": n,
                },
            )
            for n, chunk in enumerate(chunks)
        ]
        final = self.response([self.output_text("".join(chunks))])
        events.append(
            (
                "response.completed",
                {"type": "response.completed", "response": final, "sequence_number": 99},
            )
        )
        return Reply(events=events)

    def tool_call(self, name, arguments):
        call = {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": name,
            "arguments": json.dumps(arguments),
            "status": "completed",
        }
        return Reply(self.response([self.reasoning(), call]))

    def refusal(self):
        part = {"type": "refusal", "refusal": "REFUSAL-EXPLANATION"}
        return Reply(self.response([self.message(part)]))

    def truncated(self):
        details = {"reason": "max_output_tokens"}
        return Reply(
            self.response([self.output_text('{"titl')], "incomplete", incomplete_details=details)
        )

    def error(self, status, message="PROVIDER-MESSAGE", headers=None, code=None, kind="error"):
        error = {"message": message, "type": kind, "code": code, "param": None}
        return Reply({"error": error}, status=status, headers=headers)

    def broken_stream(self, chunks):
        reply = self.stream(chunks)
        reply.events = reply.events[: len(chunks)]
        return reply

    def model_not_found(self):
        return self.error(404, code="model_not_found", kind="invalid_request_error")

    def out_of_credit(self, code="credit_balance_exhausted"):
        return self.error(429, code=code, kind="insufficient_quota")


class Compatible:
    name = "openai_compatible"
    path = "/v1/chat/completions"
    state_marker = "plain-reasoning"

    usage = {
        "prompt_tokens": INPUT + CACHE_READ + CACHE_WRITE,
        "prompt_tokens_details": {"cached_tokens": CACHE_READ, "cache_write_tokens": CACHE_WRITE},
        "completion_tokens": OUTPUT,
        "total_tokens": 180,
    }

    def completion(self, message, finish="stop", usage=True):
        choice = {"index": 0, "message": message, "finish_reason": finish}
        body = {
            "id": "chat_1",
            "object": "chat.completion",
            "created": 1,
            "model": "local-model",
            "choices": [choice],
        }
        if usage:
            body["usage"] = self.usage
        return Reply(body)

    def text(self, text):
        return self.completion({"role": "assistant", "content": text})

    def stream(self, chunks):
        def chunk(choices, **extra):
            return None, {
                "id": "chat_1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "local-model",
                "choices": choices,
                **extra,
            }

        events = [
            chunk([{"index": 0, "delta": {"content": text}, "finish_reason": None}])
            for text in chunks
        ]
        events.append(chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}]))
        events.append(chunk([], usage=self.usage))
        events.append((None, "[DONE]"))
        return Reply(events=events)

    def tool_call(self, name, arguments):
        message = {
            "role": "assistant",
            "content": None,
            "reasoning_content": self.state_marker,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ],
        }
        return self.completion(message, "tool_calls")

    def refusal(self):
        return self.completion({"role": "assistant", "content": None, "refusal": "no"})

    def truncated(self):
        return self.completion({"role": "assistant", "content": '{"titl'}, "length")

    def error(self, status, message="PROVIDER-MESSAGE", headers=None, code=None, kind="error"):
        error = {"message": message, "type": kind, "code": code}
        return Reply({"error": error}, status=status, headers=headers)

    def broken_stream(self, chunks):
        reply = self.stream(chunks)
        reply.events = reply.events[: len(chunks)]
        return reply

    def model_not_found(self):
        return self.error(404, code="model_not_found")

    def out_of_credit(self):
        return self.error(429, code="insufficient_quota", kind="insufficient_quota")


class Gemini:
    name = "gemini"
    path = "/v1/interactions"
    state_marker = "dGhvdWdodC1zaWduYXR1cmU="

    usage = {
        "total_input_tokens": INPUT + CACHE_READ,
        "total_cached_tokens": CACHE_READ,
        "total_output_tokens": OUTPUT - 10,
        "total_thought_tokens": 10,
        "total_tokens": 170,
    }

    def interaction(self, steps, status="completed", **changes):
        return {
            "id": "",
            "object": "interaction",
            "model": "gemini-4-carbon",
            "status": status,
            "steps": steps,
            "usage": self.usage,
            "created": "2026-12-26T00:00:00Z",
            "updated": "2026-12-26T00:00:00Z",
            **changes,
        }

    def thought(self):
        return {"type": "thought", "signature": self.state_marker}

    @staticmethod
    def output(text):
        return {"type": "model_output", "content": [{"type": "text", "text": text}]}

    def text(self, text):
        return Reply(self.interaction([self.thought(), self.output(text)]))

    def stream(self, chunks):
        def event(kind, **data):
            return kind, {"event_type": kind, **data}

        events = [
            event("interaction.created", interaction={"id": "i", "status": "in_progress"}),
            event("step.start", index=0, step={"type": "model_output"}),
            *[
                event("step.delta", index=0, delta={"type": "text", "text": text})
                for text in chunks
            ],
            event("step.stop", index=0),
            event(
                "interaction.completed",
                interaction={"id": "i", "status": "completed", "usage": self.usage},
            ),
            (None, "[DONE]"),
        ]
        return Reply(events=events)

    def tool_call(self, name, arguments):
        call = {"type": "function_call", "id": "fc_1", "name": name, "arguments": arguments}
        return Reply(self.interaction([self.thought(), call], "requires_action"))

    def image(self, data, *, status="completed", usage=None, errors=None):
        """One picture of 1120 image tokens, after 10 of thought."""
        if usage is None:
            usage = {
                "total_input_tokens": INPUT,
                "total_output_tokens": IMAGE_TOKENS,
                "total_thought_tokens": 10,
                "output_tokens_by_modality": [{"modality": "image", "tokens": IMAGE_TOKENS}],
            }
        content = [{"type": "image", "mime_type": "image/jpeg", "data": _base64(data)}]
        steps = [] if data is None else [{"type": "model_output", "content": content}]
        extra = {"errors": errors} if errors else {}
        return Reply(self.interaction(steps, status, usage=usage, **extra))

    def refusal(self):
        return self.error(400, code="safety")

    def truncated(self):
        return Reply(self.interaction([self.output('{"titl')], "incomplete"))

    def broken_stream(self, chunks):
        reply = self.stream(chunks)
        reply.events = reply.events[: 2 + len(chunks)]
        return reply

    def model_not_found(self):
        return self.error(404, code="model_not_found")

    def out_of_credit(self):
        return self.error(402, code="payment_required")

    def error(self, status, message="PROVIDER-MESSAGE", headers=None, code=None):
        codes = {401: "authentication", 429: "rate_limit_exceeded", 500: "api_error"}
        error = {"code": code or codes.get(status, "invalid_request"), "message": message}
        return Reply({"error": error}, status=status, headers=headers)


WIRES = {wire.name: wire for wire in (Anthropic(), OpenAI(), Gemini(), Compatible())}


def make_credential(adapter, base_url="", name=None, key=KEY) -> ProviderCredential:
    credential = ProviderCredential(adapter=adapter, name=name or adapter, base_url=base_url)
    services.set_key(credential, key)
    credential.save()
    return credential


def make_model(credential, model_id=None, **values) -> AIModel:
    fields = {
        "display_name": model_id or MODEL_IDS[credential.adapter],
        "input_price": "2",
        "output_price": "10",
        "cache_read_price": "0.1",
        "cache_write_price": "2.5",
        "context_window": 1_000_000,
        "max_output_tokens": 128_000,
        "default_effort": "medium",
        "structured_output": "yes",
        "tools": "yes",
        "streaming": "yes",
        "enabled": True,
        **values,
    }
    return AIModel.objects.create(
        credential=credential, model_id=model_id or MODEL_IDS[credential.adapter], **fields
    )


def route(model, position=10, aliases=(Alias.REASONING, Alias.FAST)):
    for alias in aliases:
        ModelRoute.objects.create(alias=alias, model=model, position=position)


def connect(adapter, provider, monkeypatch, settings, **values) -> AIModel:
    """Route both aliases to a model of `adapter` that lives on the fake `provider`."""
    base_url = ""
    if adapter == Adapter.OPENAI_COMPATIBLE:
        base_url = f"{provider.url}/v1"
        settings.AI_ALLOWED_LOCAL_BASE_URLS = [*settings.AI_ALLOWED_LOCAL_BASE_URLS, base_url]
    else:
        suffix = "/v1" if adapter == "openai" else ""
        monkeypatch.setitem(transport.BASE_URLS, adapter, provider.url + suffix)
    model = make_model(make_credential(adapter, base_url), **values)
    route(model)
    return model
