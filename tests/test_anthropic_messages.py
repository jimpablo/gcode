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


def test_reply_records_how_often_it_was_asked_again(server: FakeServer):
    server.fail(529, "busy")
    server.fail(529, "still busy")
    server.say("Hello")

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "stop"
    assert reply.retries == 2


def test_failed_reply_records_how_often_it_was_asked_again(server: FakeServer):
    for _ in range(3):
        server.fail(529, "busy")

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "error"
    assert reply.retries == 2
    assert reply.started_at is not None
    assert reply.duration_ms is not None
    # Nothing arrived, so nobody knows these
    assert reply.time_to_first_token_ms is None
    assert reply.response_id is None


def test_reply_aborted_before_it_begins_records_what_is_known(server: FakeServer):
    never_sent = threading.Event()
    server.fail(529, "busy")
    server.say("Hello", waits_before_start=never_sent)
    agent = Agent(stream, "", [])

    async def abort_early() -> None:
        async with asyncio.timeout(TIME_LIMIT):
            run = asyncio.create_task(agent.prompt("Go", fake_model(server)))
            await asyncio.to_thread(server.is_waiting.wait)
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


def test_next_run_leaves_a_failed_reply_out(server: FakeServer):
    # Its Tool Call never ran, so the model hears nothing about it either
    server.say("Hel", tool_calls=[("read", {"path": "hello.py"})], cut_off=True)
    server.say("Hello")

    ask(server, "Say hi", "Try again")

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]


def test_next_run_leaves_an_aborted_reply_out(server: FakeServer):
    never_sent = threading.Event()
    server.say("Hel", never_sent, "lo")
    server.say("Hello")
    agent = Agent(stream, "", [])

    def listen(event: AgentEvent) -> None:
        if event.type == "message_update" and len(agent.messages) == 1:
            agent.abort()

    async def run_twice() -> None:
        agent.subscribe(listen)
        async with asyncio.timeout(TIME_LIMIT):
            await agent.prompt("Say hi", fake_model(server))
        await agent.prompt("Try again", fake_model(server))

    asyncio.run(run_twice())
    never_sent.set()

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
    never_sent = threading.Event()
    server.call_tools(
        ("read", {"path": "hello.py"}), input_tokens=11, waits_before_end=never_sent
    )
    agent = Agent(stream, "", [])

    replies: list[AssistantMessage] = []

    def listen(event: AgentEvent) -> None:
        if event.type == "message_start" and event.message.role == "assistant":
            replies.append(event.message)

    async def abort_halfway() -> None:
        agent.subscribe(listen)
        async with asyncio.timeout(TIME_LIMIT):
            run = asyncio.create_task(agent.prompt("Go", fake_model(server)))
            # The message grows while the reply arrives
            while not replies or not replies[0].content:
                await asyncio.sleep(0.01)
            agent.abort()
            await run

    asyncio.run(abort_halfway())
    never_sent.set()

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "aborted"
    assert reply.usage.input == 11
    assert reply.response_id == "msg_fake"
    assert reply.duration_ms is not None
    assert reply.time_to_first_token_ms is not None
    (call,) = reply.content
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
