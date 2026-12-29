"""Give the Agent a made-up model, and check what it reports and remembers."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from faux import Faux
from pydantic import BaseModel

from gcode.agent.agent import Agent
from gcode.agent.types import (
    AgentEvent,
    AgentTool,
    AutoRetryStartEvent,
    BeforeToolCall,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    ToolUpdateCallback,
)
from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    Effort,
    Message,
    Model,
    TextContent,
    ToolCall,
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
    events: list[AgentEvent] = []
    agent.subscribe(events.append)
    asyncio.run(agent.prompt(text, faux.model))
    # A copy, because the next Run of this Agent goes on with the same list
    return list(events)


def run_and_abort(agent: Agent, faux: Faux, moment: str) -> list[AgentEvent]:
    """Carry out one Run, and abort it when this kind of Agent Event arrives."""
    events: list[AgentEvent] = []

    def listen(event: AgentEvent) -> None:
        events.append(event)
        if event.type == moment:
            agent.abort()

    async def carry_out() -> None:
        # If the abort does not work, fail instead of waiting forever
        async with asyncio.timeout(5):
            await agent.prompt("Go", faux.model)

    agent.subscribe(listen)
    asyncio.run(carry_out())
    return list(events)


def run_and_steer(
    agent: Agent, faux: Faux, moment: str, *texts: str
) -> list[AgentEvent]:
    """Carry out one Run, and send messages when this kind of Agent Event first arrives."""
    events: list[AgentEvent] = []
    to_send = list(texts)

    def listen(event: AgentEvent) -> None:
        events.append(event)
        while event.type == moment and to_send:
            assert agent.steer(to_send.pop(0))

    agent.subscribe(listen)
    asyncio.run(agent.prompt("Go", faux.model))
    assert to_send == []
    return events


def last_reply(agent: Agent) -> AssistantMessage:
    """Return the last message, and check that it is the model's."""
    message = agent.messages[-1]
    assert message.role == "assistant"
    return message


def outcome(message: Message) -> tuple[str, str, bool]:
    """Return the id, text and is_error of a Tool Result. Its times always differ."""
    assert message.role == "toolResult"
    return message.tool_call_id, message.content, message.is_error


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
        if event.type == "auto_retry_start":
            # The next message_start says that the wait is over
            continue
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


def test_failed_request_is_sent_again_in_the_same_turn(faux: Faux, waits: list[float]):
    faux.fail("the connection closed", can_retry=True)
    faux.say("Hello")

    events = run(Agent(faux.stream, "", []), "Say hi", faux)

    assert [describe(event) for event in events] == [
        "agent_start",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_end assistant",
        "auto_retry_start",
        "message_start assistant",
        "message_update text_delta",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    assert events[6] == AutoRetryStartEvent(
        attempt=1, max_attempts=3, delay_ms=2000, error_message="the connection closed"
    )
    assert waits == [2]


def test_run_ends_when_the_third_retry_fails(faux: Faux, waits: list[float]):
    for number in range(1, 5):
        faux.fail(f"busy {number}", can_retry=True)
    agent = Agent(faux.stream, "", [])

    events = run(agent, "Say hi", faux)

    assert waits == [2, 4, 8]
    assert [event for event in events if event.type == "auto_retry_start"] == [
        AutoRetryStartEvent(
            attempt=attempt, max_attempts=3, delay_ms=delay_ms, error_message=error
        )
        for attempt, delay_ms, error in [
            (1, 2000, "busy 1"),
            (2, 4000, "busy 2"),
            (3, 8000, "busy 3"),
        ]
    ]
    assert [event.type for event in events[-3:]] == [
        "message_end",
        "turn_end",
        "agent_end",
    ]
    tries = agent.messages[1:]
    assert [reply.retries for reply in tries if reply.role == "assistant"] == [
        0,
        1,
        2,
        3,
    ]
    # Only the last error says how often gcode asked
    assert [reply.error_message for reply in tries if reply.role == "assistant"] == [
        "busy 1",
        "busy 2",
        "busy 3",
        "busy 4 (gcode asked 4 times)",
    ]


def test_count_starts_again_after_a_good_reply(faux: Faux, waits: list[float]):
    faux.fail("busy", can_retry=True)
    faux.fail("busy", can_retry=True)
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.fail("busy", can_retry=True)
    faux.say("Done")
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])

    events = run(agent, "Go", faux)

    assert waits == [2, 4, 2]
    replies = [message for message in agent.messages if message.role == "assistant"]
    assert [reply.retries for reply in replies] == [0, 1, 2, 0, 1]
    assert_complete(events)
    assert [event.type for event in events].count("turn_start") == 2


def test_abort_ends_the_wait_at_once(faux: Faux):
    faux.fail("busy", can_retry=True)
    agent = Agent(faux.stream, "", [])
    events: list[AgentEvent] = []

    def listen(event: AgentEvent) -> None:
        events.append(event)
        if event.type == "auto_retry_start":
            # A moment later, when gcode already waits
            asyncio.get_running_loop().call_later(0.01, agent.abort)

    async def carry_out() -> None:
        # The wait would take 2 seconds
        async with asyncio.timeout(1):
            await agent.prompt("Go", faux.model)

    agent.subscribe(listen)
    asyncio.run(carry_out())

    # The model is not asked again: faux has no more replies
    assert [describe(event) for event in events[5:]] == [
        "message_end assistant",
        "auto_retry_start",
        "message_start assistant",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    reply = last_reply(agent)
    assert reply.stop_reason == "aborted"
    assert reply.content == []
    assert reply.error_message is None
    assert reply.retries is None


def test_next_run_goes_on_after_a_crash(faux: Faux):
    crashes = [False, True, False]

    async def stream(
        model: Model, context: Context, effort: Effort | None
    ) -> AsyncIterator[AssistantMessageEvent]:
        if crashes.pop(0):
            raise KeyError("oops")
        async for event in faux.stream(model, context, effort):
            yield event

    faux.call_tools(("echo", {"text": "hi"}))
    agent = Agent(stream, "", [echo_tool(say_it_back)])

    events = run(agent, "Echo hi", faux)

    # Whoever listens sees it end like any other Run
    assert_complete(events)
    reply = last_reply(agent)
    assert reply.stop_reason == "crashed"
    assert reply.error_message
    assert reply.error_message.startswith("Traceback")
    assert reply.error_message.endswith("KeyError: 'oops'")

    # The model still knows what it did before the crash
    faux.say("Hello")
    asyncio.run(agent.prompt("Go on", faux.model))
    roles = [message.role for message in faux.contexts[-1].messages]
    assert roles == ["user", "assistant", "toolResult", "assistant", "user"]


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
    result_start = events[9]
    assert result_start.type == "message_start"
    tool_result = result_start.message
    assert outcome(tool_result) == ("call_1", "Hello", False)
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

        def listen(event: AgentEvent) -> None:
            if event.type == "tool_execution_update":
                results.append(event.partial_result)
                progress_seen.set()
            elif event.type == "tool_execution_end":
                results.append(event.result)

        agent = Agent(faux.stream, "", [echo_tool(echo)])
        agent.subscribe(listen)
        await agent.prompt("Go", faux.model)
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
    assert outcome(faux.contexts[1].messages[-1]) == ("call_1", reason, True)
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
    assert outcome(good) == ("call_2", "Hello", False)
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
    assert outcome(allowed) == ("call_2", "Hello", False)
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
    first, second = faux.contexts[1].messages[-2:]
    assert outcome(first) == ("call_1", "first", False)
    assert outcome(second) == ("call_2", "second", False)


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


def test_abort_stops_the_model_halfway(faux: Faux):
    faux.get_stuck("Hel", ("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])

    events = run_and_abort(agent, faux, "message_update")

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


def test_abort_stops_the_tool_and_all_that_should_follow(faux: Faux):
    steps = []
    faux.call_tools(("echo", {"text": "first"}), ("echo", {"text": "second"}))
    agent = Agent(faux.stream, "", [stuck_tool(steps)])

    events = run_and_abort(agent, faux, "tool_execution_update")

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
    first, second = agent.messages[2:4]
    assert outcome(first) == ("call_1", "Operation aborted", True)
    assert outcome(second) == ("call_2", "Operation aborted", True)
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

    async def echo(arguments: EchoArguments, on_update: ToolUpdateCallback) -> str:
        agent.abort()
        try:
            await asyncio.Event().wait()
        finally:
            agent.abort()
            await asyncio.sleep(0)
            steps.append("cleaned up")
        return arguments.text

    faux.call_tools(("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [echo_tool(echo)])

    run(agent, "Go", faux)

    assert steps == ["cleaned up"]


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


def test_run_stops_when_nobody_waits_for_it_anymore(faux: Faux):
    steps = []
    events: list[AgentEvent] = []
    faux.call_tools(("echo", {"text": "first"}))
    agent = Agent(faux.stream, "", [stuck_tool(steps)])
    agent.subscribe(events.append)

    async def leave_halfway() -> None:
        waiting = asyncio.create_task(agent.prompt("Go", faux.model))
        while not steps:
            await asyncio.sleep(0)
        waiting.cancel()
        await asyncio.wait([waiting], timeout=5)
        # Look now: asyncio.run stops everything at its end anyway
        assert steps == ["start first", "clean up first"]
        assert_complete(events)

    asyncio.run(leave_halfway())

    assert last_reply(agent).stop_reason == "aborted"


def test_abort_in_the_moment_the_run_starts(faux: Faux):
    events: list[AgentEvent] = []
    faux.get_stuck("Hel")
    agent = Agent(faux.stream, "", [])
    agent.subscribe(events.append)

    async def abort_at_once() -> None:
        waiting = asyncio.create_task(agent.prompt("Go", faux.model))
        # Just enough time for prompt() to begin
        await asyncio.sleep(0)
        agent.abort()
        await waiting

    asyncio.run(abort_at_once())

    assert_complete(events)
    assert last_reply(agent).stop_reason == "aborted"


def test_first_agent_event_can_already_abort_the_run(faux: Faux):
    agent = Agent(faux.stream, "", [])

    events = run_and_abort(agent, faux, "agent_start")

    # The model is not asked at all
    assert faux.contexts == []
    assert_complete(events)
    assert last_reply(agent).stop_reason == "aborted"


def test_abort_without_a_run_does_nothing(faux: Faux):
    faux.say("Hello")
    agent = Agent(faux.stream, "", [])

    agent.abort()
    run(agent, "Say hi", faux)
    agent.abort()

    assert last_reply(agent).stop_reason == "stop"


def test_second_run_is_refused_while_one_is_going_on(faux: Faux):
    steps: list[str] = []
    events: list[AgentEvent] = []
    faux.call_tools(("echo", {"text": "a"}))
    faux.say("Hello again")
    agent = Agent(faux.stream, "", [stuck_tool(steps)])
    agent.subscribe(events.append)

    async def ask_too_early() -> None:
        first = asyncio.create_task(agent.prompt("Go", faux.model))
        while not steps:
            await asyncio.sleep(0)
        with pytest.raises(RuntimeError, match="already going on"):
            await agent.prompt("Too early", faux.model)

        agent.abort()
        # The tool still cleans up, so this one is too early as well
        with pytest.raises(RuntimeError, match="already going on"):
            await agent.prompt("Too early", faux.model)
        await first
        assert_complete(events)

        await agent.prompt("Now", faux.model)

    asyncio.run(ask_too_early())

    asked = [message.content for message in agent.messages if message.role == "user"]
    assert asked == ["Go", "Now"]
    assert last_reply(agent).stop_reason == "stop"


def test_every_listener_gets_every_agent_event(faux: Faux):
    first: list[AgentEvent] = []
    second: list[AgentEvent] = []
    faux.say("Hello")
    agent = Agent(faux.stream, "", [])
    agent.subscribe(first.append)
    agent.subscribe(second.append)

    asyncio.run(agent.prompt("Say hi", faux.model))

    assert_complete(first)
    assert first == second


def test_steering_message_goes_in_after_the_tool_results(faux: Faux):
    texts = []
    faux.call_tools(("echo", {"text": "first"}), ("echo", {"text": "second"}))
    faux.say("With tabs now")
    agent = Agent(faux.stream, "", [recording_tool(texts)])

    events = run_and_steer(agent, faux, "tool_execution_start", "use tabs")

    # The tools are not stopped
    assert texts == ["first", "second"]
    steering_message = UserMessage(content="use tabs")
    question = faux.contexts[1].messages
    roles = [message.role for message in question]
    assert roles == ["user", "assistant", "toolResult", "toolResult", "user"]
    assert question[-1] == steering_message
    start = [event.type for event in events].index("turn_end")
    assert [describe(event) for event in events[start:]] == [
        "turn_end",
        "turn_start",
        "message_start user",
        "message_end user",
        "message_start assistant",
        "message_update text_delta",
        "message_end assistant",
        "turn_end",
        "agent_end",
    ]
    # The conversation and the last Agent Event have it too
    assert agent.messages == [*question, last_reply(agent)]
    last_event = events[-1]
    assert last_event.type == "agent_end"
    assert last_event.messages == agent.messages


def test_steering_message_after_the_last_turn_keeps_the_run_going(faux: Faux):
    faux.say("Done")
    faux.say("With tabs now")
    agent = Agent(faux.stream, "", [])

    events = run_and_steer(agent, faux, "message_update", "use tabs")

    roles = [message.role for message in agent.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    assert faux.contexts[1].messages == agent.messages[:3]
    assert_complete(events)
    assert [event.type for event in events].count("agent_end") == 1


def test_one_steering_message_goes_in_after_each_turn(faux: Faux):
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("One")
    faux.say("Two")
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])

    run_and_steer(agent, faux, "tool_execution_start", "first", "second")

    asked = [
        [message.content for message in context.messages if message.role == "user"]
        for context in faux.contexts
    ]
    assert asked == [["Go"], ["Go", "first"], ["Go", "first", "second"]]


def test_no_steering_message_goes_in_before_a_retry(faux: Faux, waits: list[float]):
    faux.fail("busy", can_retry=True)
    faux.say("Done")
    faux.say("With tabs now")
    agent = Agent(faux.stream, "", [])

    run_and_steer(agent, faux, "auto_retry_start", "use tabs")

    assert faux.contexts[1].messages == [UserMessage(content="Go")]
    assert faux.contexts[2].messages[-1] == UserMessage(content="use tabs")


@pytest.mark.parametrize("failure", ["error", "crash"])
def test_steering_message_comes_back_when_the_run_fails(faux: Faux, failure: str):
    async def crash(
        model: Model, context: Context, effort: Effort | None
    ) -> AsyncIterator[AssistantMessageEvent]:
        async for event in faux.stream(model, context, effort):
            yield event
        raise KeyError("oops")

    if failure == "error":
        faux.fail("bad request")
        agent = Agent(faux.stream, "", [])
    else:
        faux.say("Hel")
        agent = Agent(crash, "", [])

    events = run_and_steer(agent, faux, "message_start", "first", "second")

    assert events[-1].type == "agent_end"
    assert [message.role for message in agent.messages] == ["user", "assistant"]
    assert agent.take_back_steering_messages() == ["first", "second"]
    # They come back only once
    assert agent.take_back_steering_messages() == []


@pytest.mark.parametrize("moment", ["message_update", "tool_execution_update"])
def test_steering_message_comes_back_after_an_abort(faux: Faux, moment: str):
    if moment == "message_update":
        faux.get_stuck("Hel")
    else:
        faux.call_tools(("echo", {"text": "Hello"}))
    agent = Agent(faux.stream, "", [stuck_tool([])])

    def listen(event: AgentEvent) -> None:
        if event.type == moment:
            assert agent.steer("before")
            agent.abort()
            # The Run still cleans up, so this one does not start a new Run
            assert agent.steer("after")

    agent.subscribe(listen)
    asyncio.run(agent.prompt("Go", faux.model))

    assert last_reply(agent).stop_reason == "aborted"
    assert [m.content for m in agent.messages if m.role == "user"] == ["Go"]
    assert agent.take_back_steering_messages() == ["before", "after"]
    # The next Run does not get them. Its reply is empty, so `listen` stays quiet.
    faux.say()
    asyncio.run(agent.prompt("Go on", faux.model))
    assert agent.take_back_steering_messages() == []


def test_message_sent_right_at_agent_end_starts_a_new_run(faux: Faux):
    events: list[AgentEvent] = []
    late: list[asyncio.Task[None]] = []
    faux.say("Done")
    faux.say("Done again")
    faux.say("With tabs now")
    agent = Agent(faux.stream, "", [])

    def send() -> None:
        """Do what AgentSession does. The first prompt() has not returned yet."""
        assert not agent.steer("One more")
        run = agent.prompt("One more", faux.model)
        late.append(asyncio.create_task(run, eager_start=True))
        # The end of the first Run does not disturb the second one
        assert agent.steer("use tabs")

    def listen(event: AgentEvent) -> None:
        events.append(event)
        if event.type == "agent_end" and not late:
            # As soon as the Agent has finished what it is doing
            asyncio.get_running_loop().call_soon(send)

    async def carry_out() -> None:
        await agent.prompt("Go", faux.model)
        await late[0]

    agent.subscribe(listen)
    asyncio.run(carry_out())

    assert_complete(events)
    assert [event.type for event in events].count("agent_start") == 2
    asked = [message.content for message in agent.messages if message.role == "user"]
    assert asked == ["Go", "One more", "use tabs"]
    assert agent.take_back_steering_messages() == []


def test_message_without_a_run_does_not_wait(faux: Faux):
    agent = Agent(faux.stream, "", [])

    assert not agent.steer("Hello")

    assert agent.steering_messages == []
    assert agent.take_back_steering_messages() == []


def test_agent_says_which_steering_messages_wait(faux: Faux):
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("One")
    faux.say("Two")
    agent = Agent(faux.stream, "", [echo_tool(say_it_back)])
    waiting: list[list[str]] = []

    def listen(event: AgentEvent) -> None:
        if event.type == "tool_execution_start":
            agent.steer("first")
            agent.steer("second")
        elif event.type == "turn_start":
            waiting.append(list(agent.steering_messages))

    agent.subscribe(listen)
    asyncio.run(agent.prompt("Go", faux.model))

    assert waiting == [[], ["second"], []]


def test_prepare_user_message_runs_only_when_a_message_goes_in(faux: Faux):
    faux.call_tools(("echo", {"text": "Hello"}))
    faux.say("Done")
    seen: list[str] = []
    waiting: list[str] = []

    def prepare(text: str) -> str:
        seen.append(text)
        return f"[{text}]"

    agent = Agent(
        faux.stream,
        "",
        [echo_tool(say_it_back)],
        prepare_user_message=prepare,
    )

    def listen(event: AgentEvent) -> None:
        if event.type == "tool_execution_start":
            agent.steer("later")
            waiting.extend(agent.steering_messages)
            assert seen == ["Go"]

    agent.subscribe(listen)
    asyncio.run(agent.prompt("Go", faux.model))

    assert waiting == ["later"]
    assert seen == ["Go", "later"]
    asked = [m.content for m in faux.contexts[1].messages if m.role == "user"]
    assert asked == ["[Go]", "[later]"]


def test_prepare_user_message_skips_a_steering_message_that_comes_back(faux: Faux):
    faux.get_stuck("Hel")
    seen: list[str] = []

    def prepare(text: str) -> str:
        seen.append(text)
        return f"[{text}]"

    agent = Agent(faux.stream, "", [], prepare_user_message=prepare)

    def listen(event: AgentEvent) -> None:
        if event.type == "message_update":
            agent.steer("later")
            agent.abort()

    agent.subscribe(listen)
    asyncio.run(agent.prompt("Go", faux.model))

    assert seen == ["Go"]
    assert agent.take_back_steering_messages() == ["later"]
