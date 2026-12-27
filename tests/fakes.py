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


@contextmanager
def serve(content="ok", finish_reason="stop"):
    """A chat endpoint on localhost: yields its base URL and the (headers, body) of each request."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            requests.append((self.headers, body))
            message = {"role": "assistant", "content": content}
            answer = json.dumps({"id": "1", "object": "chat.completion", "created": 0, "model": body["model"],
                                 "choices": [{"index": 0, "finish_reason": finish_reason, "message": message}]})
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(answer.encode())))
            self.end_headers()
            self.wfile.write(answer.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
