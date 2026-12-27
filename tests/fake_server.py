"""A small local server that pretends to be a model provider.

It speaks the Anthropic Messages format. A test lines up replies first, and each
request uses one of them. The replies must be used up exactly: one request too
many, or one reply left over, fails the test.
"""

import contextlib
import json
import threading
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BufferedIOBase
from typing import Any, Self


@dataclass
class Request:
    """What gcode sent."""

    path: str
    authorization: str | None
    body: dict[str, Any]


@dataclass
class Reply:
    """One lined-up answer: an HTTP status and the pieces of its body.

    With status 0 the server says nothing, and closes the connection.
    """

    status: int
    content_type: str
    # An Event makes the server wait there until the test sets it. While it waits,
    # `FakeServer.is_waiting` is set.
    pieces: list[bytes | threading.Event]
    # The server waits for this one before it sends anything at all
    waits_before_start: threading.Event | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    # The connection breaks after the last piece, and gcode can tell that more was coming
    breaks: bool = False
    # The server sends pings while it waits for an Event
    sends_pings: bool = False


@dataclass
class Block:
    """One part of an answer: how it starts, and the pieces that fill it."""

    start: dict[str, Any]
    pieces: Sequence[dict[str, str] | threading.Event]


class FakeServer:
    def __init__(self) -> None:
        self.requests: list[Request] = []
        self.is_waiting = threading.Event()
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
        tool_calls: Sequence[tuple[str, dict[str, Any] | str]] = (),
        thinking: str = "",
        signature: str = "",
        hidden_thinking: str = "",
        stop_reason: str | None = None,
        input_tokens: int = 1,
        output_tokens: int = 1,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        starts_with_content: bool = False,
        counts_input_last: bool = False,
        omits_final_usage: bool = False,
        overlapping_tool_calls: bool = False,
        cut_off: bool = False,
        cut_in_a_character: bool = False,
        breaks: bool = False,
        error: str = "",
        waits_before_start: threading.Event | None = None,
        waits_before_end: threading.Event | None = None,
        sends_pings: bool = False,
    ) -> None:
        """Line up an answer. Each string is sent on its own, like a real model does.

        A Tool Call is a name and its arguments. The first one gets the id "call_1",
        the next one "call_2", and so on. Arguments given as a string are sent as they
        are, to try out bad JSON.

        These options copy what some providers do:
        - `hidden_thinking`: a part of the thinking is encrypted.
        - `starts_with_content`: the event that starts the text already has the first
          string in it, and the one that starts the thinking has all of it.
        - `counts_input_last`: the first event says 0 input tokens, and the last one
          has the real number.
        - `omits_final_usage`: the last event has no token counts at all.
        - `overlapping_tool_calls`: the next Tool Call starts before the last one has
          stopped.

        These are for an answer that goes wrong before it is finished:
        - `cut_off`: it just ends, as if that was all.
        - `cut_in_a_character`: the same, but only half of a Chinese character arrives.
        - `breaks`: the connection is lost.
        - `error`: the server reports this error.

        The server waits for `waits_before_start` before it sends anything, and for
        `waits_before_end` after the last part. With `sends_pings` it sends a ping every
        0.1 seconds while it waits in the middle of the answer.
        """
        if stop_reason is None:
            stop_reason = "tool_use" if tool_calls else "end_turn"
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
        blocks = []
        if thinking or signature:
            blocks.append(_thinking_block(thinking, signature, starts_with_content))
        if hidden_thinking:
            hidden = {"type": "redacted_thinking", "data": hidden_thinking}
            blocks.append(Block(hidden, []))
        if text:
            blocks.append(_text_block(text, starts_with_content))
        for name, arguments in tool_calls:
            self._tool_calls += 1
            blocks.append(_tool_block(f"call_{self._tool_calls}", name, arguments))
        pieces = [
            _sse("message_start", message=message),
            *_format_blocks(blocks, overlapping_tool_calls),
        ]
        if waits_before_end:
            pieces.append(waits_before_end)
        if cut_off or cut_in_a_character or breaks or error:
            pieces.pop()
            if cut_in_a_character:
                pieces.append("data: 好".encode()[:-1])
            if error:
                details = {"type": "overloaded_error", "message": error}
                pieces.append(_sse("error", error=details))
        else:
            pieces += [_sse("message_delta", **last_event), _sse("message_stop")]
        self._replies.append(
            Reply(
                200,
                "text/event-stream",
                pieces,
                waits_before_start,
                breaks=breaks,
                sends_pings=sends_pings,
            )
        )

    def call_tools(
        self, *calls: tuple[str, dict[str, Any] | str], **options: Any
    ) -> None:
        """Line up a reply that only asks for tools. `options` are the ones of `say`."""
        self.say(tool_calls=calls, **options)

    def fail(
        self,
        status: int,
        message: str,
        headers: Mapping[str, str] = {"retry-after-ms": "1"},
    ) -> None:
        """Line up an HTTP error. It lets gcode ask again at once, to keep tests fast."""
        self._replies.append(_error_reply(status, message, headers))

    def hang_up(self) -> None:
        """Line up a connection that is lost before the server says anything."""
        self._replies.append(Reply(0, "", []))

    def _next_reply(self, request: Request) -> Reply:
        """Remember the request, and use up one reply for it."""
        self.requests.append(request)
        if not self._replies:
            self._extra_requests += 1
            return _error_reply(400, "no reply left")
        return self._replies.popleft()

    def _wait_for(
        self, go_on: threading.Event, pings_to: BufferedIOBase | None = None
    ) -> None:
        self.is_waiting.set()
        # At most one minute
        for _ in range(600):
            if go_on.wait(0.1):
                break
            if pings_to:
                pings_to.write(_sse("ping"))
        self.is_waiting.clear()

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
                if reply.waits_before_start:
                    server._wait_for(reply.waits_before_start)
                if reply.status == 0:
                    return
                # gcode hangs up halfway when it is stopped
                with contextlib.suppress(ConnectionError):
                    self.send_response(reply.status)
                    self.send_header("Content-Type", reply.content_type)
                    if reply.breaks:
                        # Promise more than there is
                        self.send_header("Content-Length", "1000000")
                    for name, value in reply.headers.items():
                        self.send_header(name, value)
                    self.end_headers()
                    for piece in reply.pieces:
                        if isinstance(piece, threading.Event):
                            pings_to = self.wfile if reply.sends_pings else None
                            server._wait_for(piece, pings_to)
                        else:
                            self.wfile.write(piece)

            def log_message(self, format: str, *args: Any) -> None:
                """Keep the test output clean."""

        return Handler


def _sse(event_type: str, **fields: Any) -> bytes:
    """Format one server-sent event."""
    data = json.dumps({"type": event_type, **fields})
    return f"event: {event_type}\ndata: {data}\n\n".encode()


def _thinking_block(thinking: str, signature: str, starts_with_content: bool) -> Block:
    if starts_with_content:
        start = {"type": "thinking", "thinking": thinking, "signature": signature}
        return Block(start, [])
    start = {"type": "thinking", "thinking": ""}
    pieces = []
    # Some models keep their thinking to themselves and send only the signature
    if thinking:
        pieces.append({"type": "thinking_delta", "thinking": thinking})
    # Some providers do not sign it, and then "signature" is missing everywhere
    if signature:
        start["signature"] = ""
        pieces.append({"type": "signature_delta", "signature": signature})
    return Block(start, pieces)


def _text_block(
    text: tuple[str | threading.Event, ...], starts_with_content: bool
) -> Block:
    pieces = [
        {"type": "text_delta", "text": part} if isinstance(part, str) else part
        for part in text
    ]
    if starts_with_content:
        return Block({"type": "text", "text": text[0]}, pieces[1:])
    return Block({"type": "text", "text": ""}, pieces)


def _tool_block(call_id: str, name: str, arguments: dict[str, Any] | str) -> Block:
    json_text = arguments if isinstance(arguments, str) else json.dumps(arguments)
    # Real models send the arguments bit by bit too
    middle = len(json_text) // 2
    pieces = [
        {"type": "input_json_delta", "partial_json": part}
        for part in (json_text[:middle], json_text[middle:])
    ]
    return Block({"type": "tool_use", "id": call_id, "name": name, "input": {}}, pieces)


def _format_blocks(
    blocks: list[Block], overlapping_tool_calls: bool
) -> list[bytes | threading.Event]:
    """Turn blocks into server-sent events."""
    result: list[bytes | threading.Event] = []
    late_stops = []
    for index, block in enumerate(blocks):
        result.append(
            _sse("content_block_start", index=index, content_block=block.start)
        )
        for piece in block.pieces:
            if isinstance(piece, threading.Event):
                result.append(piece)
            else:
                result.append(_sse("content_block_delta", index=index, delta=piece))
        stop = _sse("content_block_stop", index=index)
        if overlapping_tool_calls and block.start["type"] == "tool_use":
            late_stops.append(stop)
        else:
            result.append(stop)
    return result + late_stops


def _error_reply(
    status: int, message: str, headers: Mapping[str, str] | None = None
) -> Reply:
    error = {"type": "invalid_request_error", "message": message}
    body = json.dumps({"type": "error", "error": error}).encode()
    return Reply(status, "application/json", [body], headers=headers or {})
