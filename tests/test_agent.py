"""Call Agent.prompt() directly, and check the Agent Events and the messages."""

import asyncio

import pytest
from fake_server import FakeServer

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import (
    AssistantMessage,
    Model,
    TextContent,
    ThinkingContent,
    Usage,
    UserMessage,
)


def fake_model(server: FakeServer) -> Model:
    return Model(
        provider="fake",
        id="fake-model",
        api="anthropic-messages",
        base_url=server.url,
        api_key="test-key",
        max_tokens=100,
    )


def run(agent: Agent, text: str, model: Model) -> list[AgentEvent]:
    """Carry out one Run and collect its Agent Events."""

    async def collect() -> list[AgentEvent]:
        return [event async for event in agent.prompt(text, model)]

    return asyncio.run(collect())


def describe(event: AgentEvent) -> str:
    """Name an Agent Event, and say whose message it is about."""
    if event.type == "message_update":
        return f"message_update {event.assistant_message_event.type}"
    if event.type == "message_start" or event.type == "message_end":
        return f"{event.type} {event.message.role}"
    return event.type


def test_run_without_tools_reports_agent_events_in_order(server: FakeServer):
    server.say("Hel", "lo", thinking="A greeting.")

    events = run(Agent(stream), "Say hi", fake_model(server))

    assert [describe(event) for event in events] == [
        "agent_start",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_update thinking_delta",
        "message_update text_delta",
        "message_update text_delta",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]


def test_run_ends_with_agent_end_when_the_model_fails(server: FakeServer):
    server.fail(400, "bad request")

    events = run(Agent(stream), "Say hi", fake_model(server))

    assert [describe(event) for event in events] == [
        "agent_start",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]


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

    last_event = run(Agent(stream), "Say hi", fake_model(server))[-1]

    assert last_event.type == "agent_end"
    assert last_event.messages == [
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


def test_input_tokens_can_arrive_at_the_end(server: FakeServer):
    server.say("Hello", input_tokens=11, output_tokens=22, counts_input_last=True)
    agent = Agent(stream)

    run(agent, "Say hi", fake_model(server))

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.usage == Usage(input=11, output=22)


def test_reply_is_complete_without_a_final_token_count(server: FakeServer):
    server.say("Hello", input_tokens=11, omits_final_usage=True)
    agent = Agent(stream)

    run(agent, "Say hi", fake_model(server))

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == "stop"
    assert reply.usage == Usage(input=11)


@pytest.mark.parametrize(
    ("sent", "recorded"), [("max_tokens", "length"), ("refusal", "error")]
)
def test_reply_records_why_it_stopped(server: FakeServer, sent: str, recorded: str):
    server.say("Hello", stop_reason=sent)
    agent = Agent(stream)

    run(agent, "Say hi", fake_model(server))

    reply = agent.messages[-1]
    assert isinstance(reply, AssistantMessage)
    assert reply.stop_reason == recorded
    if recorded == "error":
        assert reply.error_message == "The model stopped early: refusal"


def test_second_run_sends_the_first_one_along(server: FakeServer):
    server.say("Hello", thinking="A greeting.", signature="signed")
    server.say("Hello again")
    agent = Agent(stream)

    run(agent, "Say hi", fake_model(server))
    run(agent, "Once more", fake_model(server))

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "thinking",
                    "thinking": "A greeting.",
                    "signature": "signed",
                },
                {"type": "text", "text": "Hello"},
            ],
        },
        {"role": "user", "content": "Once more"},
    ]


def test_next_run_leaves_a_failed_reply_out(server: FakeServer):
    server.fail(400, "bad request")
    server.say("Hello")
    agent = Agent(stream)

    run(agent, "Say hi", fake_model(server))
    run(agent, "Try again", fake_model(server))

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]
