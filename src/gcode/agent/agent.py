"""The Agent remembers the conversation and starts Runs."""

import asyncio
from collections.abc import Sequence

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
    ) -> None:
        self.messages: list[Message] = []
        self._stream = stream
        self._system_prompt = system_prompt
        self._tools = tools
        self._before_tool_call = before_tool_call
        self._listeners: list[AgentEventSink] = []
        self._run: asyncio.Task[None] | None = None

    def subscribe(self, listener: AgentEventSink) -> None:
        """Call `listener` with every Agent Event, at the moment it happens.

        The loop waits until it returns, so it has to be quick.
        """
        self._listeners.append(listener)

    async def prompt(self, text: str, model: Model) -> None:
        """Carry out one Run. If the loop breaks, its error comes out here."""
        # The loop works in its own task, so that an abort stops nothing else. Begin
        # right now: a task that is cancelled before it has begun does nothing at all,
        # so the Run would not even report its end.
        run = asyncio.create_task(self._run_loop(text, model), eager_start=True)
        try:
            await asyncio.wait([run])
        finally:
            # Whoever waits here can also be cancelled. Never let a Run go on alone,
            # even if this interrupts the cleanup after an abort.
            run.cancel()
            await asyncio.wait([run])
        # After an abort the task may count as cancelled. That is not an error: the Run
        # has ended in order.
        if not run.cancelled():
            run.result()

    async def _run_loop(self, text: str, model: Model) -> None:
        # Set it here, so that even the first listener can abort the Run
        self._run = asyncio.current_task()
        await run_agent_loop(
            UserMessage(content=text),
            self.messages,
            model,
            self._stream,
            self._system_prompt,
            self._tools,
            self._before_tool_call,
            self._emit,
        )

    def _emit(self, event: AgentEvent) -> None:
        if event.type == "agent_end":
            self.messages.extend(event.messages)
        for listener in self._listeners:
            listener(event)

    def abort(self) -> None:
        """Stop the current Run, if there is one. It still ends with `agent_end`."""
        if self._run:
            self._run.cancel()
            # Forget the Run. A second cancel would interrupt its cleanup.
            self._run = None
