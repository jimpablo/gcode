"""The Agent remembers the conversation and starts Runs."""

import asyncio
import traceback
from collections.abc import Sequence

from gcode.agent.agent_loop import run_agent_loop
from gcode.agent.types import (
    AgentEndEvent,
    AgentEvent,
    AgentEventSink,
    AgentTool,
    BeforeToolCall,
    MessageEndEvent,
    MessageStartEvent,
    PrepareUserMessage,
    StreamFn,
    TurnEndEvent,
)
from gcode.ai.types import AssistantMessage, Effort, Message, Model, UserMessage


class Agent:
    # `tools` is a Sequence, so that a list of some kind of AgentTool fits too
    def __init__(
        self,
        stream: StreamFn,
        system_prompt: str,
        tools: Sequence[AgentTool],
        before_tool_call: BeforeToolCall | None = None,
        messages: Sequence[Message] = (),
        prepare_user_message: PrepareUserMessage | None = None,
    ) -> None:
        # The conversation goes on after these
        self.messages = list(messages)
        # True from the start of a Run until all listeners have heard `agent_end`, also
        # while an abort cleans up
        self.is_running = False
        # The Steering Messages that wait for the end of a Turn
        self.steering_messages: list[str] = []
        self._stream = stream
        self._system_prompt = system_prompt
        self._tools = tools
        self._before_tool_call = before_tool_call
        self._prepare_user_message = prepare_user_message
        self._listeners: list[AgentEventSink] = []
        # The Steering Messages that were still waiting when their Run ended. They have a
        # list of their own, or the next Run would get them.
        self._left_over: list[str] = []
        self._run: asyncio.Task[None] | None = None

    def subscribe(self, listener: AgentEventSink) -> None:
        """Call `listener` with every Agent Event, at the moment it happens.

        The loop waits until it returns, so it has to be quick.
        """
        self._listeners.append(listener)

    async def prompt(
        self, text: str, model: Model, effort: Effort | None = None
    ) -> None:
        """Carry out one Run. It ends with `agent_end`, even after a bug in the loop.

        There can only be one Run at a time.
        """
        if self.is_running:
            raise RuntimeError("A Run is already going on")
        # The loop works in its own task, so that an abort stops nothing else. Begin
        # right now: a task that is cancelled before it has begun does nothing at all,
        # so the Run would not even report its end.
        run = asyncio.create_task(self._run_loop(text, model, effort), eager_start=True)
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

    def steer(self, text: str) -> bool:
        """Send a message into the current Run. It goes in after a Turn, one per Turn.

        Return False when no Run is going on. The message then has to start a new one.
        """
        if self.is_running:
            self.steering_messages.append(text)
        return self.is_running

    def take_back_steering_messages(self) -> list[str]:
        """Return the messages that did not go in before their Run ended. Only once."""
        messages, self._left_over = self._left_over, []
        return messages

    def _make_user_message(self, text: str) -> UserMessage:
        if self._prepare_user_message:
            text = self._prepare_user_message(text)
        return UserMessage(content=text)

    def _take_steering_message(self) -> UserMessage | None:
        if not self.steering_messages:
            return None
        return self._make_user_message(self.steering_messages.pop(0))

    async def _run_loop(self, text: str, model: Model, effort: Effort | None) -> None:
        # Set it here, so that even the first listener can abort the Run
        self._run = asyncio.current_task()
        self.is_running = True
        try:
            await run_agent_loop(
                self._make_user_message(text),
                # A copy, because the loop adds the new messages itself
                list(self.messages),
                model,
                effort,
                self._stream,
                self._system_prompt,
                self._tools,
                self._before_tool_call,
                self._take_steering_message,
                self._emit,
            )
        except Exception as error:  # noqa: BLE001
            self._end_crashed_run(model, error)
        finally:
            self.is_running = False
            self._left_over += self.steering_messages
            self.steering_messages = []

    def _end_crashed_run(self, model: Model, error: Exception) -> None:
        """End the Run like any other, with a last reply that says what broke."""
        reply = AssistantMessage(
            provider=model.provider,
            api=model.api,
            model=model.id,
            stop_reason="crashed",
            # The message alone, such as 'id', does not help to find a bug
            error_message="".join(traceback.format_exception(error)).rstrip(),
        )
        self._emit(MessageStartEvent(message=reply))
        self._emit(MessageEndEvent(message=reply))
        self._emit(TurnEndEvent(message=reply, tool_results=[]))
        self._emit(AgentEndEvent(messages=[reply]))

    def _emit(self, event: AgentEvent) -> None:
        if event.type == "message_end":
            self.messages.append(event.message)
        for listener in self._listeners:
            listener(event)

    def abort(self) -> None:
        """Stop the current Run, if there is one. It still ends with `agent_end`."""
        if self._run:
            self._run.cancel()
            # Forget the Run. A second cancel would interrupt its cleanup.
            self._run = None
