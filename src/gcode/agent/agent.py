"""The Agent remembers the conversation and starts Runs."""

import asyncio
from collections.abc import AsyncIterator, Sequence

from gcode.agent.agent_loop import run_agent_loop
from gcode.agent.types import (
    AgentEvent,
    AgentEventSink,
    AgentTool,
    BeforeToolCall,
    StreamFn,
)
from gcode.ai.types import Message, Model, UserMessage


class Agent:
    # `tools` is a Sequence, so that a list of some kind of AgentTool fits too
    def __init__(
        self,
        stream: StreamFn,
        system_prompt: str,
        tools: Sequence[AgentTool],
        before_tool_call: BeforeToolCall | None = None,
        on_event: AgentEventSink | None = None,
    ) -> None:
        """`on_event` gets every Agent Event at the moment it happens.

        It gets them all, even when the reader of the Run is slow or leaves early.
        """
        self.messages: list[Message] = []
        self._stream = stream
        self._system_prompt = system_prompt
        self._tools = tools
        self._before_tool_call = before_tool_call
        self._on_event = on_event
        self._run: asyncio.Task[None] | None = None

    async def prompt(self, text: str, model: Model) -> AsyncIterator[AgentEvent]:
        """Start a Run, and report everything that happens in it."""
        # The loop works in its own task and puts its Agent Events in a queue, so it
        # does not depend on who reads them. None says that the loop is finished.
        events: asyncio.Queue[AgentEvent | None] = asyncio.Queue()

        def emit(event: AgentEvent) -> None:
            if event.type == "agent_end":
                self.messages.extend(event.messages)
            if self._on_event:
                self._on_event(event)
            events.put_nowait(event)

        run = asyncio.create_task(
            run_agent_loop(
                UserMessage(content=text),
                self.messages,
                model,
                self._stream,
                self._system_prompt,
                self._tools,
                self._before_tool_call,
                emit,
            ),
            # Begin right now. A task that is cancelled before it has begun does
            # nothing at all, so the Run would not even report its end.
            eager_start=True,
        )
        run.add_done_callback(lambda _: events.put_nowait(None))
        self._run = run
        try:
            while (event := await events.get()) is not None:
                yield event
            # Raises the loop's error, if there was one. After an abort the task may count
            # as cancelled. That is not an error: the Run has ended in order.
            if not run.cancelled():
                await run
        finally:
            # The reader can also leave early. Never let a Run go on alone, even if this
            # interrupts the cleanup after an abort.
            run.cancel()
            await asyncio.wait([run])

    def abort(self) -> None:
        """Stop the current Run, if there is one. It still ends with `agent_end`."""
        if self._run:
            self._run.cancel()
            # Forget the Run. A second cancel would interrupt its cleanup.
            self._run = None
