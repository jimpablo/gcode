"""A small local server that pretends to be a model provider.

It speaks the Anthropic Messages format. A test lines up replies first, and each
request uses one of them. The replies must be used up exactly: one request too
many, or one reply left over, fails the test.
"""

import json
import threading
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self


@dataclass
class Request:
    """What gcode sent."""

    path: str
    authorization: str | None
    body: dict[str, Any]


@dataclass
class Reply:
    """One lined-up answer: an HTTP status and the pieces of its body."""

    status: int
    content_type: str
    # An Event makes the server wait there until the test sets it
    pieces: list[bytes | threading.Event]


class FakeServer:
    def __init__(self) -> None:
        self.requests: list[Request] = []
        self._replies: deque[Reply] = deque()
        self._extra_requests = 0
        self._tool_calls = 0
        self._http = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.url = f"http://127.0.0.1:{self._http.server_port}"

    def __enter__(self) -> Self:
        # A short poll keeps stopping fast
        threading.Thread(
            target=self._http.serve_forever, args=(0.01,), daemon=True
        ).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._http.shutdown()
        self._http.server_close()
        assert self._extra_requests == 0, (
            f"gcode sent {self._extra_requests} more request(s) than expected"
        )
        assert not self._replies, f"{len(self._replies)} reply(s) were never used"

    def say(
        self,
        *text: str | threading.Event,
        tool_calls: Sequence[tuple[str, dict[str, Any]]] = (),
        thinking: str = "",
        signature: str = "",
        hidden_thinking: str = "",
        stop_reason: str = "end_turn",
        input_tokens: int = 1,
        output_tokens: int = 1,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        counts_input_last: bool = False,
        omits_final_usage: bool = False,
        overlapping_tool_calls: bool = False,
        cut_off: bool = False,
    ) -> None:
        """Line up an answer. Each string is sent on its own, like a real model does.

        These options copy what some providers do:
        - `hidden_thinking`: a part of the thinking is encrypted.
        - `counts_input_last`: the first event says 0 input tokens, and the last one
          has the real number.
        - `omits_final_usage`: the last event has no token counts at all.
        - `overlapping_tool_calls`: the next Tool Call starts before the last one has
          stopped.
        - `cut_off`: the connection closes before the answer is finished.
        """
        last_event: dict[str, Any] = {
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
        }
        if not omits_final_usage:
            last_event["usage"] = {"output_tokens": output_tokens}
        if counts_input_last:
            last_event["usage"]["input_tokens"] = input_tokens
        message = {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": "fake",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 0 if counts_input_last else input_tokens,
                "output_tokens": 0,
                "cache_read_input_tokens": cache_read_tokens,
                "cache_creation_input_tokens": cache_write_tokens,
            },
        }
        pieces: list[bytes | threading.Event] = [_sse("message_start", message=message)]
        index = 0
        # Some models keep their thinking to themselves and send only the signature
        if thinking or signature:
            block = {"type": "thinking", "thinking": "", "signature": ""}
            pieces.append(_sse("content_block_start", index=index, content_block=block))
            if thinking:
                pieces.append(_delta(index, type="thinking_delta", thinking=thinking))
            pieces.append(_delta(index, type="signature_delta", signature=signature))
            pieces.append(_sse("content_block_stop", index=index))
            index += 1
        if hidden_thinking:
            block = {"type": "redacted_thinking", "data": hidden_thinking}
            pieces.append(_sse("content_block_start", index=index, content_block=block))
            pieces.append(_sse("content_block_stop", index=index))
            index += 1
        if text:
            block = {"type": "text", "text": ""}
            pieces.append(_sse("content_block_start", index=index, content_block=block))
            for part in text:
                if isinstance(part, threading.Event):
                    pieces.append(part)
                else:
                    pieces.append(_delta(index, type="text_delta", text=part))
            pieces.append(_sse("content_block_stop", index=index))
            index += 1
        stops = []
        for name, arguments in tool_calls:
            self._tool_calls += 1
            block = {
                "type": "tool_use",
                "id": f"call_{self._tool_calls}",
                "name": name,
                "input": {},
            }
            pieces.append(_sse("content_block_start", index=index, content_block=block))
            # Real models send the arguments bit by bit too
            whole = json.dumps(arguments)
            middle = len(whole) // 2
            for part in (whole[:middle], whole[middle:]):
                pieces.append(_delta(index, type="input_json_delta", partial_json=part))
            stops.append(_sse("content_block_stop", index=index))
            if not overlapping_tool_calls:
                pieces.append(stops.pop())
            index += 1
        pieces += stops
        if cut_off:
            pieces.pop()
        else:
            pieces += [_sse("message_delta", **last_event), _sse("message_stop")]
        self._replies.append(Reply(200, "text/event-stream", pieces))

    def call_tools(self, *calls: tuple[str, dict[str, Any]], **options: Any) -> None:
        """Line up a reply that asks for tools. Each call is a name and its arguments.

        The first call gets the id "call_1", the next one "call_2", and so on.
        `options` are the ones of `say`.
        """
        self.say(tool_calls=calls, stop_reason="tool_use", **options)

    def fail(self, status: int, message: str) -> None:
        """Line up an HTTP error."""
        self._replies.append(_error_reply(status, message))

    def _next_reply(self, request: Request) -> Reply:
        """Remember the request, and use up one reply for it."""
        self.requests.append(request)
        if not self._replies:
            self._extra_requests += 1
            return _error_reply(400, "no reply left")
        return self._replies.popleft()

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                request = Request(
                    path=self.path,
                    authorization=self.headers["Authorization"],
                    body=json.loads(body),
                )
                reply = server._next_reply(request)
                self.send_response(reply.status)
                self.send_header("Content-Type", reply.content_type)
                self.end_headers()
                for piece in reply.pieces:
                    if isinstance(piece, threading.Event):
                        piece.wait(timeout=10)
                    else:
                        self.wfile.write(piece)

            def log_message(self, format: str, *args: Any) -> None:
                """Keep the test output clean."""

        return Handler


def _sse(event_type: str, **fields: Any) -> bytes:
    """Format one server-sent event."""
    data = json.dumps({"type": event_type, **fields})
    return f"event: {event_type}\ndata: {data}\n\n".encode()


def _delta(index: int, **delta: str) -> bytes:
    """Format the next piece of a content block."""
    return _sse("content_block_delta", index=index, delta=delta)


def _error_reply(status: int, message: str) -> Reply:
    error = {"type": "invalid_request_error", "message": message}
    body = json.dumps({"type": "error", "error": error}).encode()
    return Reply(status, "application/json", [body])
