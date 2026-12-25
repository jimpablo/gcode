"""Check what gcode sends and understands in the Anthropic Messages format."""

import asyncio

import pytest
from conftest import Gcode, provider
from fake_server import FakeServer

from gcode.agent.agent import Agent
from gcode.ai.stream import stream
from gcode.ai.types import (
    AssistantMessage,
    Message,
    Model,
    TextContent,
    ThinkingContent,
    Usage,
    UserMessage,
)


def test_input_tokens_can_arrive_at_the_end(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello", input_tokens=11, output_tokens=22, counts_input_last=True)

    result = gcode.run("Say hi")

    assert result.stderr.startswith("Tokens: 11 input, 22 output")


def test_reply_is_complete_without_a_final_token_count(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello", input_tokens=11, omits_final_usage=True)

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stderr.startswith("Tokens: 11 input, 0 output")


def test_refusal_is_an_error(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello", stop_reason="refusal")

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert "Error: The model stopped early: refusal\n" in result.stderr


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
    # Some models do this before a Tool Call, but the official API refuses blank text
    server.say(
        "\n\n", tool_calls=[("read", {"path": "hello.py"})], stop_reason="tool_use"
    )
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


def ask(server: FakeServer, *prompts: str) -> list[Message]:
    """Start one Run for each prompt, and return the whole conversation."""
    model = Model(
        provider="fake",
        id="fake-model",
        api="anthropic-messages",
        base_url=server.url,
        api_key="test-key",
        max_tokens=100,
    )
    agent = Agent(stream, "", [])

    async def run_all() -> None:
        for prompt in prompts:
            async for _ in agent.prompt(prompt, model):
                pass

    asyncio.run(run_all())
    return agent.messages


def test_reply_records_where_it_came_from(server: FakeServer):
    server.say(
        "Hello",
        thinking="A greeting.",
        signature="signed",
        input_tokens=11,
        output_tokens=22,
        cache_read_tokens=33,
        cache_write_tokens=44,
    )

    assert ask(server, "Say hi") == [
        UserMessage(content="Say hi"),
        AssistantMessage(
            content=[
                ThinkingContent(thinking="A greeting.", signature="signed"),
                TextContent(text="Hello"),
            ],
            provider="fake",
            api="anthropic-messages",
            model="fake-model",
            usage=Usage(input=11, output=22, cache_read=33, cache_write=44),
            stop_reason="stop",
        ),
    ]


def test_reply_records_that_it_got_too_long(server: FakeServer):
    server.say("Hello", stop_reason="max_tokens")

    reply = ask(server, "Say hi")[-1]

    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "length"


def test_next_run_leaves_a_failed_reply_out(server: FakeServer):
    server.say("Hel", cut_off=True)
    server.say("Hello")

    ask(server, "Say hi", "Try again")

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]


def test_next_run_leaves_a_blank_reply_out(server: FakeServer):
    server.say("\n\n")
    server.say("Hello")

    ask(server, "Say hi", "Try again")

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]
