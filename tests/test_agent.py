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
    BeforeToolCall,
    MessageStartEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    ToolUpdateCallback,
)
from gcode.ai.types import (
    AssistantMessage,
    TextContent,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)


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


def recording_tool(texts: list[str]) -> AgentTool:
    """Make a tool called "echo" that also adds each text it gets to `texts`."""

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        texts.append(arguments.text)
        return arguments.text

    return echo_tool(echo)


def stuck_tool(steps: list[str]) -> AgentTool:
    """Make a tool called "echo" that never ends. `steps` tells what it has done."""

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        steps.append(f"start {arguments.text}")
        on_update("Hel")
        try:
            await asyncio.Event().wait()
        finally:
            # A real tool needs a moment too, to stop what it has started
            await asyncio.sleep(0.01)
            steps.append(f"clean up {arguments.text}")
        return arguments.text

    return echo_tool(echo)


def run(agent: Agent, text: str, faux: Faux) -> list[AgentEvent]:
    """Carry out one Run and collect its Agent Events."""

    async def collect() -> list[AgentEvent]:
        return [event async for event in agent.prompt(text, faux.model)]

    return asyncio.run(collect())


def run_and_abort(
    agent: Agent, faux: Faux, moment: str, *, reader_is_busy: bool = False
) -> list[AgentEvent]:
    """Carry out one Run, and abort it when this kind of Agent Event arrives.

    A busy reader does not look at the next Agent Event before the Run is over.
    """

    async def collect() -> list[AgentEvent]:
        events = []
        # If the abort does not work, fail instead of waiting forever
        async with asyncio.timeout(5):
            async for event in agent.prompt("Go", faux.model):
                events.append(event)
                if event.type == moment:
                    agent.abort()
                    while reader_is_busy and not agent.messages:
                        await asyncio.sleep(0.01)
        return events

    return asyncio.run(collect())


def last_reply(agent: Agent) -> AssistantMessage:
    """Return the last message, and check that it is the model's."""
    message = agent.messages[-1]
    assert message.role == "assistant"
    return message


def describe(event: AgentEvent) -> str:
    """Name an Agent Event, and say whose message it is about."""
    if event.type == "message_update":
        return f"message_update {event.assistant_message_event.type}"
    if event.type == "message_start" or event.type == "message_end":
        return f"{event.type} {event.message.role}"
    return event.type


def assert_complete(events: list[AgentEvent]) -> None:
    """Check that everything that starts also ends, and that agent_end comes last."""
    open_starts = []
    for event in events:
        if event.type.endswith("_start"):
            open_starts.append(event.type)
        elif event.type.endswith("_end"):
            assert open_starts.pop() == event.type.replace("_end", "_start")
    assert open_starts == []
    assert events[-1].type == "agent_end"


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


def test_error_in_the_loop_reaches_the_reader(faux: Faux):
    # No reply is lined up, so the made-up model raises an error. A real one never does
    # that, but a bug in the loop must not go unnoticed.
    with pytest.raises(AssertionError, match="asked once more than expected"):
        run(Agent(faux.stream, "", []), "Say hi", faux)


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


@pytest.mark.parametrize(
    ("name", "arguments", "reason"),
    [
        ("sing", {"text": "Hello"}, "Tool sing not found"),
        # Not even the name of the tool is right, so that comes first
        ("sing", "null", "Tool sing not found"),
        ("echo", {}, "Field required"),
        ("echo", {"text": 5}, "should be a valid string"),
        ("echo", "null", "not a JSON object: null"),
    ],
)
def test_run_goes_on_after_a_bad_tool_call(
    faux: Faux, name: str, arguments: dict | str, reason: str
):
    faux.call_tools((name, arguments), ("echo", {"text": "Hello"}))
    faux.say("Done")

    events = run(Agent(faux.stream, "", [echo_tool(say_it_back)]), "Go", faux)

    bad, good = faux.contexts[1].messages[-2:]
    assert bad.role == "toolResult"
    assert bad.is_error is True
    assert reason in bad.content
    assert good == ToolResultMessage(
        tool_call_id="call_2", content="Hello", is_error=False
    )
    assert_complete(events)


def test_tool_calls_in_a_reply_that_got_too_long_do_not_run(faux: Faux):
    texts = []
    faux.call_tools(
        ("echo", {"text": "first"}), ("echo", {"text": "second"}), too_long=True
    )
    faux.call_tools(("echo", {"text": "third"}))
    faux.say("Done")

    events = run(Agent(faux.stream, "", [recording_tool(texts)]), "Go", faux)

    assert texts == ["third"]
    first, second = faux.contexts[1].messages[-2:]
    for result in (first, second):
        assert result.role == "toolResult"
        assert result.is_error is True
        assert "Call the tool again" in result.content
    assert_complete(events)


async def refuse(call: ToolCall) -> str | None:
    return "Hands off!" if call.arguments["text"] == "secret" else None


async def crash(call: ToolCall) -> str | None:
    if call.arguments["text"] == "secret":
        raise RuntimeError("Hands off!")
    return None


# When the check itself goes wrong, the tool must not run either
@pytest.mark.parametrize("before_tool_call", [refuse, crash])
def test_before_tool_call_can_block_a_tool(
    faux: Faux, before_tool_call: BeforeToolCall
):
    texts = []
    faux.call_tools(("echo", {"text": "secret"}), ("echo", {"text": "Hello"}))
    faux.say("Done")

    agent = Agent(faux.stream, "", [recording_tool(texts)], before_tool_call)
    events = run(agent, "Go", faux)

    assert texts == ["Hello"]
    blocked, allowed = faux.contexts[1].messages[-2:]
    assert blocked.role == "toolResult"
    assert blocked.is_error is True
    assert "Hands off!" in blocked.content
    assert allowed == ToolResultMessage(
        tool_call_id="call_2", content="Hello", is_error=False
    )
    assert_complete(events)


def test_before_tool_call_only_sees_calls_that_can_run(faux: Faux):
    seen = []

    async def before_tool_call(call: ToolCall) -> str | None:
        seen.append(call.id)
        return None

    faux.call_tools(
        ("sing", {"text": "Hello"}),
        ("echo", {}),
        ("echo", "null"),
        ("echo", {"text": "Hello"}),
    )
    faux.say("Done")

    tools = [echo_tool(say_it_back)]
    run(Agent(faux.stream, "", tools, before_tool_call), "Go", faux)

    assert seen == ["call_4"]


def test_tool_calls_in_a_failed_reply_do_not_run(faux: Faux):
    texts = []
    faux.fail("the connection closed", ("echo", {"text": "Hello"}))

    events = run(Agent(faux.stream, "", [recording_tool(texts)]), "Go", faux)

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


@pytest.mark.parametrize("reader_is_busy", [False, True])
def test_abort_stops_the_model_halfway(faux: Faux, reader_is_busy: bool):
    faux.get_stuck("Hel", ("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])

    events = run_and_abort(agent, faux, "message_update", reader_is_busy=reader_is_busy)

    # The tool does not run: the model may not have finished asking for it
    assert [describe(event) for event in events] == [
        "agent_start",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_update text_delta",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    reply = last_reply(agent)
    assert reply.stop_reason == "aborted"
    assert reply.content[0] == TextContent(text="Hel")


@pytest.mark.parametrize("reader_is_busy", [False, True])
def test_abort_stops_the_tool_and_all_that_should_follow(
    faux: Faux, reader_is_busy: bool
):
    steps = []
    faux.call_tools(("echo", {"text": "first"}), ("echo", {"text": "second"}))
    agent = Agent(faux.stream, "", [stuck_tool(steps)])

    events = run_and_abort(
        agent, faux, "tool_execution_update", reader_is_busy=reader_is_busy
    )

    # The second tool never starts, and the model is not asked again
    assert steps == ["start first", "clean up first"]
    assert [describe(event) for event in events[6:]] == [
        "tool_execution_start",
        "tool_execution_update",
        "tool_execution_end",
        "message_start toolResult",
        "message_end toolResult",
        "tool_execution_start",
        "tool_execution_end",
        "message_start toolResult",
        "message_end toolResult",
        "turn_end",
        "turn_start",
        "message_start assistant",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    assert agent.messages[2:4] == [
        ToolResultMessage(
            tool_call_id="call_1", content="Operation aborted", is_error=True
        ),
        ToolResultMessage(
            tool_call_id="call_2", content="Operation aborted", is_error=True
        ),
    ]
    # The reply that asked for the tools was complete. An empty one records the abort.
    reply = last_reply(agent)
    assert reply.stop_reason == "aborted"
    assert reply.content == []


def test_next_run_goes_on_after_an_abort(faux: Faux):
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Welcome back")
    agent = Agent(faux.stream, "", [stuck_tool([])])

    run_and_abort(agent, faux, "tool_execution_update")
    aborted_run = list(agent.messages)
    run(agent, "Go on", faux)

    assert faux.contexts[1].messages == [*aborted_run, UserMessage(content="Go on")]
    assert last_reply(agent).stop_reason == "stop"


def test_second_abort_does_not_interrupt_the_cleanup(faux: Faux):
    steps = []
    faux.call_tools(("echo", {"text": "first"}))
    agent = Agent(faux.stream, "", [stuck_tool(steps)])

    async def abort_twice() -> None:
        async for event in agent.prompt("Go", faux.model):
            if event.type == "tool_execution_update":
                agent.abort()
                # Now the cleanup begins, and it takes longer than this
                await asyncio.sleep(0)
                agent.abort()

    asyncio.run(abort_twice())

    assert steps == ["start first", "clean up first"]


def test_abort_counts_when_the_tool_times_out_in_the_same_moment(faux: Faux):
    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        # The time is up at once, so asyncio does both before the tool can go on
        async with asyncio.timeout(0):
            asyncio.get_running_loop().call_soon(agent.abort)
            await asyncio.Event().wait()
        return arguments.text

    faux.call_tools(("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [echo_tool(echo)])

    run(agent, "Go", faux)

    assert last_reply(agent).stop_reason == "aborted"


def test_abort_can_come_from_inside_a_tool(faux: Faux):
    texts = []

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        texts.append(arguments.text)
        agent.abort()
        return arguments.text

    faux.call_tools(("echo", {"text": "first"}), ("echo", {"text": "second"}))
    agent = Agent(faux.stream, "", [echo_tool(echo)])

    events = run(agent, "Go", faux)

    assert texts == ["first"]
    assert_complete(events)
    assert last_reply(agent).stop_reason == "aborted"


def test_abort_can_come_from_inside_before_tool_call(faux: Faux):
    texts = []

    async def before_tool_call(call: ToolCall) -> str | None:
        agent.abort()
        return None

    faux.call_tools(("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [recording_tool(texts)], before_tool_call)

    events = run(agent, "Go", faux)

    assert texts == []
    assert_complete(events)
    assert last_reply(agent).stop_reason == "aborted"


def test_run_stops_when_its_reader_leaves(faux: Faux):
    steps = []
    faux.call_tools(("echo", {"text": "first"}))
    agent = Agent(faux.stream, "", [stuck_tool(steps)])

    async def leave_halfway() -> list[str]:
        async def read() -> None:
            async for _ in agent.prompt("Go", faux.model):
                pass

        reader = asyncio.create_task(read())
        while not steps:
            await asyncio.sleep(0)
        reader.cancel()
        await asyncio.wait([reader])
        # Look now: asyncio.run stops everything at its end anyway
        return list(steps)

    assert asyncio.run(leave_halfway()) == ["start first", "clean up first"]


def test_abort_in_the_moment_the_run_starts(faux: Faux):
    faux.get_stuck("Hel")
    agent = Agent(faux.stream, "", [])

    async def abort_at_once() -> list[AgentEvent]:
        async def read() -> list[AgentEvent]:
            return [event async for event in agent.prompt("Go", faux.model)]

        reader = asyncio.create_task(read())
        # Just enough time for the reader to ask for the first Agent Event
        await asyncio.sleep(0)
        agent.abort()
        return await reader

    events = asyncio.run(abort_at_once())

    assert_complete(events)
    assert last_reply(agent).stop_reason == "aborted"


def test_abort_without_a_run_does_nothing(faux: Faux):
    faux.say("Hello")
    agent = Agent(faux.stream, "", [])

    agent.abort()
    run(agent, "Say hi", faux)
    agent.abort()

    assert last_reply(agent).stop_reason == "stop"


def test_on_event_does_not_wait_for_the_reader(faux: Faux):
    faux.call_tools(("echo", {"text": "Hi"}))
    faux.say("Done")
    reported: list[AgentEvent] = []
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)], on_event=reported.append)

    async def read_slowly() -> list[AgentEvent]:
        events = []
        async with asyncio.timeout(5):
            async for event in agent.prompt("Go", faux.model):
                # It has always seen the Agent Event before the reader does
                assert event in reported
                events.append(event)
                # Look at the next one only when the Run is over
                while reported[-1].type != "agent_end":
                    await asyncio.sleep(0)
        return events

    assert asyncio.run(read_slowly()) == reported
    assert_complete(reported)


def test_on_event_gets_everything_when_the_reader_leaves(faux: Faux):
    faux.get_stuck("Hel")
    reported: list[AgentEvent] = []
    agent = Agent(faux.stream, "", [], on_event=reported.append)

    async def leave_at_once() -> None:
        async for _ in agent.prompt("Go", faux.model):
            break

    asyncio.run(leave_at_once())

    assert_complete(reported)
    assert last_reply(agent).stop_reason == "aborted"


def test_on_crash_does_not_need_a_reader(faux: Faux):
    crashes: list[Exception] = []
    # The Agent asks for a reply that nobody lined up
    agent = Agent(faux.stream, "", [], on_crash=crashes.append)

    async def leave_at_once() -> None:
        async for _ in agent.prompt("Go", faux.model):
            break
        await asyncio.sleep(0.01)
        assert len(crashes) == 1

    asyncio.run(leave_at_once())

    assert isinstance(crashes[0], AssertionError)


def test_on_crash_is_not_for_an_abort(faux: Faux):
    crashes: list[Exception] = []
    faux.get_stuck("Hel")
    agent = Agent(faux.stream, "", [], on_crash=crashes.append)

    run_and_abort(agent, faux, "message_update")

    assert crashes == []
