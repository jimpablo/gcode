"""A model that only exists in tests. Its stream() stands in for the AI layer's.

A test lines up replies first, and each question uses one of them. The replies must
be used up exactly: one question too many, or one reply left over, fails the test.
"""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Self

from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    DoneEvent,
    Effort,
    ErrorEvent,
    Model,
    StartEvent,
    TextContent,
    TextDeltaEvent,
    ThinkingContent,
    ThinkingDeltaEvent,
    ToolCall,
)


@dataclass
class Reply:
    """One lined-up reply."""

    thinking: str = ""
    text: tuple[str, ...] = ()
    tool_calls: list[ToolCall] = field(default_factory=list)
    error: str = ""
    can_retry: bool = False
    too_long: bool = False
    stuck: bool = False


class Faux:
    def __init__(self) -> None:
        # What the model got to see, one Context for each question
        self.contexts: list[Context] = []
        self.model = Model(
            provider="faux",
            id="faux-model",
            api="anthropic-messages",
            base_url="",
            api_key="",
            max_tokens=100,
        )
        self._replies: deque[Reply] = deque()
        self._tool_calls = 0
        self._asked_too_often = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        # Say it here: the Agent turns an error in stream() into a crashed Run
        assert not self._asked_too_often, "The model was asked more than expected"
        assert not self._replies, f"{len(self._replies)} reply(s) were never used"

    def say(self, *text: str, thinking: str = "") -> None:
        """Line up an answer. Each string arrives on its own."""
        self._replies.append(Reply(thinking=thinking, text=text))

    def call_tools(
        self, *calls: tuple[str, dict[str, Any] | str], too_long: bool = False
    ) -> None:
        """Line up a reply that asks for tools. Each call is a name and its arguments.

        The first call gets the id "call_1", the next one "call_2", and so on.
        Arguments given as a string are what the model sent instead of a JSON object.
        `too_long` means that the reply reached the length limit.
        """
        tool_calls = self._make_tool_calls(calls)
        self._replies.append(Reply(tool_calls=tool_calls, too_long=too_long))

    def fail(
        self, message: str, *calls: tuple[str, dict[str, Any]], can_retry: bool = False
    ) -> None:
        """Line up a reply that goes wrong, maybe after it asked for tools.

        `can_retry` means that another try may help.
        """
        tool_calls = self._make_tool_calls(calls)
        self._replies.append(
            Reply(tool_calls=tool_calls, error=message, can_retry=can_retry)
        )

    def get_stuck(self, text: str, *calls: tuple[str, dict[str, Any]]) -> None:
        """Line up a reply that stops halfway and never ends. Only an abort helps."""
        tool_calls = self._make_tool_calls(calls)
        self._replies.append(Reply(text=(text,), tool_calls=tool_calls, stuck=True))

    def _make_tool_calls(
        self, calls: Sequence[tuple[str, dict[str, Any] | str]]
    ) -> list[ToolCall]:
        result = []
        for name, arguments in calls:
            self._tool_calls += 1
            call_id = f"call_{self._tool_calls}"
            if isinstance(arguments, str):
                error = f"not a JSON object: {arguments}"
                call = ToolCall(
                    id=call_id, name=name, arguments={}, arguments_error=error
                )
            else:
                call = ToolCall(id=call_id, name=name, arguments=arguments)
            result.append(call)
        return result

    async def stream(
        self, model: Model, context: Context, effort: Effort | None
    ) -> AsyncIterator[AssistantMessageEvent]:
        """Use up one reply. `partial` grows on the way, like with a real model."""
        self.contexts.append(context)
        if not self._replies:
            self._asked_too_often = True
        reply = self._replies.popleft()
        message = AssistantMessage(
            provider=model.provider, api=model.api, model=model.id
        )
        yield StartEvent(partial=message)
        # A real model always takes a moment
        await asyncio.sleep(0)
        if reply.thinking:
            thinking = ThinkingContent(thinking=reply.thinking, signature="signed")
            message.content.append(thinking)
            yield ThinkingDeltaEvent(delta=reply.thinking, partial=message)
        if reply.text:
            text = TextContent(text="")
            message.content.append(text)
            for piece in reply.text:
                text.text += piece
                yield TextDeltaEvent(delta=piece, partial=message)
        message.content += reply.tool_calls
        if reply.stuck:
            await asyncio.Event().wait()
        if reply.error:
            message.stop_reason = "error"
            message.error_message = reply.error
            yield ErrorEvent(message=message, can_retry=reply.can_retry)
        else:
            if reply.too_long:
                message.stop_reason = "length"
            else:
                message.stop_reason = "toolUse" if reply.tool_calls else "stop"
            yield DoneEvent(message=message)
