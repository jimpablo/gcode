"""Check what gcode sends and understands in the Anthropic Messages format."""

import asyncio
import threading
import time
from datetime import datetime, timedelta

import pytest
from conftest import Gcode, provider
from fake_server import FakeServer

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import (
    AssistantMessage,
    Message,
    Model,
    TextContent,
    ToolCall,
    Usage,
)


def test_refusal_is_an_error(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello", stop_reason="refusal")

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert "Error: The model stopped early: refusal\n" in result.stderr


def test_answer_can_begin_in_the_start_event(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # Anthropic never does this, but gateways like LiteLLM do
    server.say(
        "Let me ",
        "look.",
        tool_calls=[("read", {"path": "hello.py"})],
        thinking="I need the file.",
        signature="signed",
        starts_with_content=True,
    )
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.stdout == "Hello\n"
    thinking, text, _ = server.requests[1].body["messages"][1]["content"]
    assert thinking["thinking"] == "I need the file."
    assert thinking["signature"] == "signed"
    assert text["text"] == "Let me look."


@pytest.mark.parametrize(
    "bad_arguments",
    [
        '{"path": hello.py}',
        # Fine as JSON, but no object
        "null",
        # Python can read these three, but they cannot be sent back
        '{"path": "hello.py", "limit": NaN}',
        '{"path": "hello.py", "limit": 1e999}',
        '{"path": "\\ud83d"}',
    ],
)
def test_model_can_correct_broken_arguments(
    gcode: Gcode, server: FakeServer, bad_arguments: str
):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("read", bad_arguments))
    server.say("Done")

    result = gcode.run("Read hello.py")

    assert result.returncode == 0
    assert result.stdout == "Done\n"
    _, reply, tool_results = server.requests[1].body["messages"]
    assert reply["content"][0]["input"] == {}
    (tool_result,) = tool_results["content"]
    assert tool_result["is_error"] is True
    assert tool_result["content"].startswith("Invalid arguments for read: ")
    assert bad_arguments in tool_result["content"]


def test_model_is_asked_again_when_its_tool_call_is_cut_short(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(
        ("write", {"path": "a.txt", "content": "Hi"}),
        ("write", '{"path": "b.txt", "content": "Hel'),
        stop_reason="max_tokens",
    )
    server.say("Done")

    result = gcode.run("Write two files")

    assert result.returncode == 0
    assert result.stdout == "Done\n"
    assert list(gcode.project.iterdir()) == []
    tool_results = server.requests[1].body["messages"][-1]["content"]
    assert [part["tool_use_id"] for part in tool_results] == ["call_1", "call_2"]
    for tool_result in tool_results:
        assert tool_result["is_error"] is True
        # The reason is the length, not the JSON
        assert "length limit" in tool_result["content"]
        assert "Invalid arguments" not in tool_result["content"]


def test_thinking_goes_back_unchanged(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(
        ("read", {"path": "hello.py"}),
        thinking="I need the file.",
        signature="signed",
        hidden_thinking="encrypted",
    )
    server.say("Hello")

    gcode.run("Say hi")

    assert server.requests[1].body["messages"][1]["content"] == [
        {"type": "thinking", "thinking": "I need the file.", "signature": "signed"},
        {"type": "redacted_thinking", "data": "encrypted"},
        {
            "type": "tool_use",
            "id": "call_1",
            "name": "read",
            "input": {"path": "hello.py"},
        },
    ]


def test_blank_text_does_not_go_back(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # Some models do this before a Tool Call, but Anthropic refuses to get it back
    server.say("\n\n", tool_calls=[("read", {"path": "hello.py"})])
    server.say("Hello")

    gcode.run("Say hi")

    reply = server.requests[1].body["messages"][1]
    assert [part["type"] for part in reply["content"]] == ["tool_use"]


@pytest.mark.parametrize("overlapping", [False, True])
def test_all_tool_results_go_back_in_one_message(
    gcode: Gcode, server: FakeServer, overlapping: bool
):
    gcode.write_models({"fake": provider(server, "model")})
    (gcode.project / "a.txt").write_text("I am a", encoding="utf-8")
    (gcode.project / "b.txt").write_text("I am b", encoding="utf-8")
    server.call_tools(
        ("read", {"path": "a.txt"}),
        ("read", {"path": "b.txt"}),
        overlapping_tool_calls=overlapping,
    )
    server.say("Done")

    gcode.run("Read both")

    question, tool_calls, tool_results = server.requests[1].body["messages"]
    assert question["role"] == "user"
    assert [call["input"] for call in tool_calls["content"]] == [
        {"path": "a.txt"},
        {"path": "b.txt"},
    ]
    assert tool_results["role"] == "user"
    results = [
        (part["tool_use_id"], part["content"]) for part in tool_results["content"]
    ]
    assert results == [("call_1", "I am a"), ("call_2", "I am b")]


# The gcode command does not show the rest, so these tests ask the Agent


# The first request takes about a second, and much longer on a busy computer
TIME_LIMIT = 30


def fake_model(server: FakeServer) -> Model:
    return Model(
        provider="fake",
        id="fake-model",
        api="anthropic-messages",
        base_url=server.url,
        api_key="test-key",
        max_tokens=100,
    )


def ask(server: FakeServer, *prompts: str) -> list[Message]:
    """Start one Run for each prompt, and return the whole conversation."""
    agent = Agent(stream, "", [])

    async def run_all() -> None:
        for prompt in prompts:
            await agent.prompt(prompt, fake_model(server))

    asyncio.run(run_all())
    return agent.messages


def test_text_is_passed_on_while_it_arrives(server: FakeServer):
    first_part_seen = threading.Event()
    server.say("Hello", first_part_seen, " world")
    parts = []
    agent = Agent(stream, "", [])

    def listen(event: AgentEvent) -> None:
        if event.type == "message_update":
            update = event.assistant_message_event
            if update.type == "text_delta":
                parts.append(update.delta)
                first_part_seen.set()

    async def run() -> None:
        agent.subscribe(listen)
        # The server waits longer than this before it sends the rest on its own
        async with asyncio.timeout(TIME_LIMIT):
            await agent.prompt("Hi", fake_model(server))

    asyncio.run(run())

    assert parts == ["Hello", " world"]


def test_reply_records_its_tokens(server: FakeServer):
    server.say(
        "Hello",
        input_tokens=11,
        output_tokens=22,
        cache_read_tokens=33,
        cache_write_tokens=44,
    )

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.usage == Usage(input=11, output=22, cache_read=33, cache_write=44)


def test_input_tokens_can_arrive_at_the_end(server: FakeServer):
    server.say("Hello", input_tokens=11, output_tokens=22, counts_input_last=True)

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.usage == Usage(input=11, output=22)


def test_reply_is_complete_without_a_final_token_count(server: FakeServer):
    server.say("Hello", input_tokens=11, omits_final_usage=True)

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "stop"
    assert reply.usage == Usage(input=11, output=0)


def test_reply_records_where_it_came_from(server: FakeServer):
    server.say("Hello")

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.provider == "fake"
    assert reply.api == "anthropic-messages"
    assert reply.model == "fake-model"
    assert reply.stop_reason == "stop"


def ask_step_by_step(server: FakeServer, go_on: threading.Event) -> AssistantMessage:
    """Ask once, and set `go_on` 0.1 s after the reply has started a part."""
    agent = Agent(stream, "", [])
    replies: list[AssistantMessage] = []

    def listen(event: AgentEvent) -> None:
        if event.type == "message_start" and event.message.role == "assistant":
            replies.append(event.message)

    async def run() -> None:
        agent.subscribe(listen)
        async with asyncio.timeout(TIME_LIMIT):
            run = asyncio.create_task(agent.prompt("Go", fake_model(server)))
            # The message grows while the reply arrives
            while not replies or not replies[0].content:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            go_on.set()
            await run

    asyncio.run(run())
    return replies[0]


def test_reply_records_how_long_it_took(server: FakeServer):
    first_part_seen = threading.Event()
    server.say("Hello", first_part_seen, " world")
    agent = Agent(stream, "", [])

    def listen(event: AgentEvent) -> None:
        if event.type == "message_update" and not first_part_seen.is_set():
            # Nothing goes on during this sleep, so the rest has to come later
            time.sleep(0.1)
            first_part_seen.set()

    agent.subscribe(listen)
    before = datetime.now().astimezone()
    asyncio.run(agent.prompt("Say hi", fake_model(server)))
    after = datetime.now().astimezone()

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.started_at is not None
    assert reply.duration_ms is not None
    assert reply.time_to_first_token_ms is not None
    assert reply.duration_ms - reply.time_to_first_token_ms >= 100
    assert before <= reply.started_at
    assert reply.started_at + timedelta(milliseconds=reply.duration_ms - 1) <= after


def test_first_token_can_be_a_tool_call(server: FakeServer):
    go_on = threading.Event()
    server.call_tools(("read", {"path": "hello.py"}), waits_before_end=go_on)
    server.say("Done")

    reply = ask_step_by_step(server, go_on)

    assert reply.duration_ms is not None
    assert reply.time_to_first_token_ms is not None
    assert reply.duration_ms - reply.time_to_first_token_ms >= 100


# DeepSeek starts an empty part long before it sends the first piece of it. A gateway
# may send an empty piece, too.
@pytest.mark.parametrize("empty_pieces", [[], [""]])
def test_empty_start_is_not_the_first_token(
    server: FakeServer, empty_pieces: list[str]
):
    go_on = threading.Event()
    server.say(*empty_pieces, go_on, "Hello")

    reply = ask_step_by_step(server, go_on)

    assert reply.time_to_first_token_ms is not None
    assert reply.time_to_first_token_ms >= 100


def replies_in(messages: list[Message]) -> list[AssistantMessage]:
    """Return what came from the model, with the tries that failed."""
    return [message for message in messages if message.role == "assistant"]


@pytest.mark.parametrize("status", [408, 409, 429, 500, 503, 529])
def test_asks_again_after_this_status(server: FakeServer, status: int):
    server.fail(status, "come back later")
    server.say("Hello")

    failed, reply = replies_in(ask(server, "Say hi"))

    assert failed.stop_reason == "error"
    assert failed.error_message
    assert "come back later" in failed.error_message
    assert reply.stop_reason == "stop"
    assert server.requests[1] == server.requests[0]


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413, 422])
def test_does_not_ask_again_after_this_status(server: FakeServer, status: int):
    server.fail(status, "never do that again")

    (failed,) = replies_in(ask(server, "Say hi"))

    assert failed.stop_reason == "error"
    assert failed.error_message
    assert "never do that again" in failed.error_message
    # One try is what everyone expects, so the error does not count
    assert "asked" not in failed.error_message


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"retry-after": "7"}, 7),
        ({"retry-after-ms": "1500"}, 1.5),
        # The first one is more exact
        ({"retry-after-ms": "1500", "retry-after": "2"}, 1.5),
        ({"retry-after-ms": "soon", "retry-after": "7"}, 7),
        # The longest wait that gcode accepts
        ({"retry-after": "300"}, 300),
        # gcode only reads whole numbers
        ({"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}, 2),
        ({"retry-after": "inf"}, 2),
        ({"retry-after": "-5"}, 2),
        ({}, 2),
    ],
)
def test_waits_as_long_as_the_server_says(
    server: FakeServer, waits: list[float], headers: dict[str, str], seconds: float
):
    server.fail(429, "busy", headers)
    server.say("Hello")

    ask(server, "Say hi")

    assert waits == [seconds]


def test_does_not_wait_longer_than_five_minutes(server: FakeServer, waits: list[float]):
    server.fail(429, "busy", {"retry-after": "7"})
    server.fail(429, "plan used up", {"retry-after": "301"})

    _, failed = replies_in(ask(server, "Say hi"))

    assert waits == [7]
    assert failed.stop_reason == "error"
    assert failed.error_message
    assert "plan used up" in failed.error_message
    assert failed.error_message.endswith(
        "(the server asks to wait 0 h 6 min) (gcode asked 2 times)"
    )


@pytest.mark.parametrize(
    "what_goes_wrong",
    [
        {"breaks": True},
        {"cut_off": True},
        {"cut_in_a_character": True},
        {"error": "Overloaded"},
    ],
)
def test_asks_again_when_the_reply_fails_halfway(
    server: FakeServer, waits: list[float], what_goes_wrong: dict
):
    call = ("read", {"path": "hello.py"})
    server.say("Hel", tool_calls=[call], input_tokens=11, **what_goes_wrong)
    server.say("Hello")
    server.say("Bye")

    messages = ask(server, "Say hi", "Thanks")

    failed, reply, _ = replies_in(messages)
    # The Session gets what did arrive
    assert failed.content[0] == TextContent(text="Hel")
    assert failed.usage.input == 11
    assert failed.stop_reason == "error"
    assert failed.started_at is not None
    assert failed.duration_ms is not None
    assert failed.time_to_first_token_ms is not None
    assert reply.stop_reason == "stop"
    assert waits == [2]
    # But the model hears nothing about it, not even in the next Run
    assert server.requests[1] == server.requests[0]
    assert server.requests[2].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "assistant", "content": [{"type": "text", "text": "Hello"}]},
        {"role": "user", "content": "Thanks"},
    ]


def test_asks_again_when_the_connection_is_lost_before_the_reply(
    server: FakeServer, waits: list[float]
):
    server.hang_up()
    server.say("Hello")

    failed, reply = replies_in(ask(server, "Say hi"))

    assert failed.stop_reason == "error"
    # Nothing arrived, so nobody knows these
    assert failed.time_to_first_token_ms is None
    assert failed.response_id is None
    assert reply.stop_reason == "stop"
    assert waits == [2]


@pytest.fixture
def short_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let gcode give up on a silent server after 1 second."""
    monkeypatch.setattr("gcode.ai.api.anthropic_messages.MAX_WAIT_MS", 1000)


@pytest.mark.usefixtures("short_limit")
def test_asks_again_when_the_server_says_nothing(
    server: FakeServer, waits: list[float]
):
    never_sent = threading.Event()
    server.say("Hello", waits_before_start=never_sent)
    server.say("Hel", never_sent, "lo")
    server.say("Hello")

    before_the_reply, halfway, reply = replies_in(ask(server, "Say hi"))
    never_sent.set()

    assert before_the_reply.content == []
    assert before_the_reply.error_message
    assert before_the_reply.error_message.endswith("timed out after 1s")
    assert halfway.content == [TextContent(text="Hel")]
    assert halfway.error_message
    assert halfway.error_message.endswith("timed out after 1s")
    assert reply.stop_reason == "stop"
    assert waits == [2, 4]


@pytest.mark.usefixtures("short_limit")
def test_does_not_give_up_on_a_slow_reply_with_pings(server: FakeServer):
    go_on = threading.Event()
    server.say(go_on, "Hello", sends_pings=True)
    # Longer than the limit
    timer = threading.Timer(2, go_on.set)
    timer.start()

    (reply,) = replies_in(ask(server, "Say hi"))
    timer.join()

    assert reply.content == [TextContent(text="Hello")]
    assert reply.duration_ms is not None
    assert reply.duration_ms > 1000


def test_asks_again_when_there_is_no_connection(waits: list[float]):
    with FakeServer() as server:
        model = fake_model(server)
    # The server has stopped, so nobody listens there anymore
    agent = Agent(stream, "", [])

    asyncio.run(agent.prompt("Say hi", model))

    assert [reply.retries for reply in replies_in(agent.messages)] == [0, 1, 2, 3]
    assert waits == [2, 4, 8]


def test_reply_aborted_before_it_begins_records_what_is_known(server: FakeServer):
    never_sent = threading.Event()
    server.fail(529, "busy")
    server.say("Hello", waits_before_start=never_sent)
    agent = Agent(stream, "", [])

    async def abort_early() -> None:
        async with asyncio.timeout(TIME_LIMIT):
            run = asyncio.create_task(agent.prompt("Go", fake_model(server)))
            # With a limit of its own: a thread cannot be cancelled
            assert await asyncio.to_thread(server.is_waiting.wait, TIME_LIMIT)
            agent.abort()
            await run

    asyncio.run(abort_early())
    never_sent.set()

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "aborted"
    assert reply.retries == 1
    assert reply.started_at is not None
    assert reply.duration_ms is not None
    assert reply.time_to_first_token_ms is None


def test_reply_records_that_it_got_too_long(server: FakeServer):
    server.say("Hello", stop_reason="max_tokens")

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "length"


def abort_in_a_tool_call(agent: Agent, server: FakeServer) -> None:
    """Start a Run, and abort it when the reply has some text and a Tool Call."""
    never_sent = threading.Event()
    server.say(
        "Hel",
        tool_calls=[("read", {"path": "hello.py"})],
        input_tokens=11,
        waits_before_end=never_sent,
    )
    replies: list[AssistantMessage] = []

    def listen(event: AgentEvent) -> None:
        if event.type == "message_start" and event.message.role == "assistant":
            replies.append(event.message)

    async def abort_halfway() -> None:
        agent.subscribe(listen)
        async with asyncio.timeout(TIME_LIMIT):
            run = asyncio.create_task(agent.prompt("Say hi", fake_model(server)))
            # The message grows while the reply arrives
            while not replies or len(replies[0].content) < 2:
                await asyncio.sleep(0.01)
            agent.abort()
            await run

    asyncio.run(abort_halfway())
    never_sent.set()


def test_next_run_leaves_an_aborted_reply_out(server: FakeServer):
    agent = Agent(stream, "", [])
    abort_in_a_tool_call(agent, server)

    server.say("Hello")
    asyncio.run(agent.prompt("Try again", fake_model(server)))

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]


def test_next_run_goes_on_after_a_crash_in_a_tool_call(server: FakeServer):
    server.call_tools(("read", {"path": "hello.py"}))
    server.say("Hello")
    agent = Agent(stream, "", [])

    def broken_screen(event: AgentEvent) -> None:
        if event.type == "tool_execution_end":
            raise KeyError("oops")

    async def run_twice() -> None:
        agent.subscribe(broken_screen)
        await agent.prompt("Read hello.py", fake_model(server))
        await agent.prompt("Go on", fake_model(server))

    asyncio.run(run_twice())

    prompt, reply, tool_results, next_prompt = server.requests[1].body["messages"]
    assert prompt["content"] == "Read hello.py"
    assert reply["content"][0]["id"] == "call_1"
    (tool_result,) = tool_results["content"]
    assert tool_result["tool_use_id"] == "call_1"
    assert tool_result["is_error"] is True
    assert "may have partly run" in tool_result["content"]
    assert next_prompt["content"] == "Go on"


def test_aborted_reply_keeps_what_has_arrived(server: FakeServer):
    agent = Agent(stream, "", [])

    abort_in_a_tool_call(agent, server)

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "aborted"
    assert reply.usage.input == 11
    assert reply.response_id == "msg_fake"
    assert reply.duration_ms is not None
    assert reply.time_to_first_token_ms is not None
    _, call = reply.content
    assert isinstance(call, ToolCall)
    assert call.name == "read"


def test_next_run_leaves_a_blank_reply_out(server: FakeServer):
    server.say("\n\n")
    server.say("Hello")

    ask(server, "Say hi", "Try again")

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]
