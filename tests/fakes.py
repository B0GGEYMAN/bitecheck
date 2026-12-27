"""A chat model with fixed answers, so no test needs a key."""
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage


class Fake(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, *args, **kwargs):
        """A new message each time, as a real model gives: the listed one never gets an id."""
        result = super()._generate(*args, **kwargs)
        result.generations[0].message = result.generations[0].message.model_copy()
        return result


def reply(text, tokens=10):
    usage = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return AIMessage(content=text, usage_metadata=usage)


def json_reply(obj):
    return reply(f"```json\n{json.dumps(obj)}\n```")


def point_at(monkeypatch, url):
    """Send the real client to `url` with a made-up key, whatever this machine has set."""
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_API_URL", "BITECHECK_EFFORT",
                 "BITECHECK_FINDER_MODEL", "BITECHECK_WRITER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BITECHECK_BACKEND", "api")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")


def _events(blocks, stop_reason):
    """The server-sent events of one streamed message."""
    usage = {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 100,
             "cache_creation_input_tokens": 20}
    yield {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "content": [],
                                                "model": "fake", "stop_reason": None, "stop_sequence": None,
                                                "usage": usage}}
    for index, block in enumerate(blocks):
        start, deltas = dict(block), []
        if block["type"] == "text":
            start["text"] = ""
            deltas = [{"type": "text_delta", "text": block["text"]}]
        elif block["type"] == "thinking":
            start.update(thinking="", signature="")
            deltas = [{"type": "thinking_delta", "thinking": block["thinking"]},
                      {"type": "signature_delta", "signature": block["signature"]}]
        elif block["type"] == "tool_use":
            start["input"] = {}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        yield {"type": "content_block_start", "index": index, "content_block": start}
        for delta in deltas:
            yield {"type": "content_block_delta", "index": index, "delta": delta}
        yield {"type": "content_block_stop", "index": index}
    yield {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
           "usage": {**usage, "output_tokens": 5}}
    yield {"type": "message_stop"}


def says(text, stop_reason="end_turn"):
    return [{"type": "text", "text": text}], stop_reason


@contextmanager
def serve(*replies):
    """A Messages API on localhost that streams `replies` in turn: yields its URL and each request's
    (headers, body)."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.headers, json.loads(self.rfile.read(int(self.headers["content-length"])))))
            blocks, stop_reason = replies[min(len(requests), len(replies)) - 1]
            answer = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
                             for e in _events(blocks, stop_reason)).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
