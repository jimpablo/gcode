"""Give the Agent a made-up model, and check what it reports and remembers."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from faux import Faux
from pydantic import BaseModel

from gcode.agent.agent import Agent
from gcode.agent.types import (
    AgentEvent,
    AgentTool,
    MessageStartEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    ToolUpdateCallback,
)
from gcode.ai.types import ToolResultMessage, UserMessage


class EchoArguments(BaseModel):
    text: str


async def say_it_back(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
    return arguments.text


def echo_tool(
    execute: Callable[[EchoArguments, ToolUpdateCallback], Awaitable[str]],
) -> AgentTool:
    """Make a tool called "echo" that does what `execute` does."""
    return AgentTool(
        name="echo",
        description="Say it back.",
        parameters=EchoArguments,
        execute=execute,
    )


def run(agent: Agent, text: str, faux: Faux) -> list[AgentEvent]:
    """Carry out one Run and collect its Agent Events."""

    async def collect() -> list[AgentEvent]:
        return [event async for event in agent.prompt(text, faux.model)]

    return asyncio.run(collect())


def describe(event: AgentEvent) -> str:
    """Name an Agent Event, and say whose message it is about."""
    if event.type == "message_update":
        return f"message_update {event.assistant_message_event.type}"
    if event.type == "message_start" or event.type == "message_end":
        return f"{event.type} {event.message.role}"
    return event.type


def test_run_without_tools_reports_agent_events_in_order(faux: Faux):
    faux.say("Hel", "lo", thinking="A greeting.")

    events = run(Agent(faux.stream, "", []), "Say hi", faux)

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


def test_run_ends_with_agent_end_when_the_model_fails(faux: Faux):
    faux.fail("bad request")

    events = run(Agent(faux.stream, "", []), "Say hi", faux)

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


def test_run_with_a_tool_reports_agent_events_in_order(faux: Faux):
    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        on_update("Hel")
        return arguments.text

    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Done")

    events = run(Agent(faux.stream, "", [echo_tool(echo)]), "Go", faux)

    assert [describe(event) for event in events] == [
        "agent_start",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_end assistant",
        "tool_execution_start",
        "tool_execution_update",
        "tool_execution_end",
        "message_start toolResult",
        "message_end toolResult",
        "turn_end",
        "turn_start",
        "message_start assistant",
        "message_update text_delta",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    assert events[6:9] == [
        ToolExecutionStartEvent(
            tool_call_id="call_1", tool_name="echo", args={"text": "Hello"}
        ),
        ToolExecutionUpdateEvent(
            tool_call_id="call_1",
            tool_name="echo",
            args={"text": "Hello"},
            partial_result="Hel",
        ),
        ToolExecutionEndEvent(
            tool_call_id="call_1", tool_name="echo", result="Hello", is_error=False
        ),
    ]
    tool_result = ToolResultMessage(
        tool_call_id="call_1", content="Hello", is_error=False
    )
    assert events[9] == MessageStartEvent(message=tool_result)
    first_turn_end = events[11]
    assert first_turn_end.type == "turn_end"
    assert first_turn_end.tool_results == [tool_result]


def test_progress_arrives_while_the_tool_is_still_running(faux: Faux):
    async def collect_with_a_waiting_tool() -> list[str]:
        progress_seen = asyncio.Event()

        async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
            on_update("Hel")
            # Goes on only after the test has seen the progress
            await asyncio.wait_for(progress_seen.wait(), timeout=1)
            return arguments.text

        results = []
        agent = Agent(faux.stream, "", [echo_tool(echo)])
        async for event in agent.prompt("Go", faux.model):
            if event.type == "tool_execution_update":
                results.append(event.partial_result)
                progress_seen.set()
            elif event.type == "tool_execution_end":
                results.append(event.result)
        return results

    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Done")

    assert asyncio.run(collect_with_a_waiting_tool()) == ["Hel", "Hello"]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (RuntimeError("no voice today"), "no voice today"),
        # Many errors have no message, but the model must never get an empty reason
        (TimeoutError(), "TimeoutError"),
    ],
)
def test_model_hears_about_a_tool_that_fails(faux: Faux, error: Exception, reason: str):
    async def broken(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        raise error

    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Too bad")

    events = run(Agent(faux.stream, "", [echo_tool(broken)]), "Go", faux)

    end_event = ToolExecutionEndEvent(
        tool_call_id="call_1", tool_name="echo", result=reason, is_error=True
    )
    assert end_event in events
    assert faux.contexts[1].messages[-1] == ToolResultMessage(
        tool_call_id="call_1", content=reason, is_error=True
    )
    assert events[-1].type == "agent_end"


def test_tool_calls_in_a_failed_reply_do_not_run(faux: Faux):
    texts = []

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        texts.append(arguments.text)
        return arguments.text

    faux.fail("the connection closed", ("echo", {"text": "Hello"}))

    events = run(Agent(faux.stream, "", [echo_tool(echo)]), "Go", faux)

    assert texts == []
    assert [event.type for event in events[-2:]] == ["turn_end", "agent_end"]


def test_tool_calls_run_one_after_another(faux: Faux):
    steps = []

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        steps.append(f"start {arguments.text}")
        # Gives another tool the chance to start, if it could
        await asyncio.sleep(0.01)
        steps.append(f"end {arguments.text}")
        return arguments.text

    faux.call_tools(("echo", {"text": "first"}), ("echo", {"text": "second"}))
    faux.say("Done")

    run(Agent(faux.stream, "", [echo_tool(echo)]), "Go", faux)

    assert steps == ["start first", "end first", "start second", "end second"]
    assert faux.contexts[1].messages[-2:] == [
        ToolResultMessage(tool_call_id="call_1", content="first", is_error=False),
        ToolResultMessage(tool_call_id="call_2", content="second", is_error=False),
    ]


def test_model_gets_the_system_prompt_and_the_tools(faux: Faux):
    tool = echo_tool(say_it_back)
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Done")

    run(Agent(faux.stream, "Be nice.", [tool]), "Go", faux)

    for context in faux.contexts:
        assert context.system_prompt == "Be nice."
        assert context.tools == [tool]


def test_second_run_sees_the_first_one(faux: Faux):
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Done")
    faux.say("Done again")

    first_run = run(agent, "Go", faux)
    run(agent, "Once more", faux)

    last_event = first_run[-1]
    assert last_event.type == "agent_end"
    assert [message.role for message in last_event.messages] == [
        "user",
        "assistant",
        "toolResult",
        "assistant",
    ]
    assert faux.contexts[2].messages == [
        *last_event.messages,
        UserMessage(content="Once more"),
    ]
