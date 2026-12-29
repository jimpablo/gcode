"""The words the Agent layer uses: tools it can run, and the Agent Events it reports."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel

from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    Effort,
    Message,
    Model,
    Tool,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

# The shape of the AI layer's stream(). Tests can pass in something else.
StreamFn = Callable[
    [Model, Context, Effort | None], AsyncIterator[AssistantMessageEvent]
]

# A tool can call this while it runs, to show the result so far
ToolUpdateCallback = Callable[[str], None]

# Looks at a Tool Call right before the tool runs. It returns None to let the tool run,
# or a reason to block it. The model gets to see the reason.
BeforeToolCall = Callable[[ToolCall], Awaitable[str | None]]

# Returns the next Steering Message, or None when none is waiting. The loop asks after
# each Turn, and whatever it gets goes in.
TakeSteeringMessage = Callable[[], UserMessage | None]

# Turns a user's text into what goes into the conversation, right when it goes in.
PrepareUserMessage = Callable[[str], str]


class AgentTool(Tool):
    """A tool that the Agent layer can run.

    `execute` returns the text for the model. When the tool fails, it raises an error,
    and the model gets the error's message. An abort cancels `execute`: it then has to
    stop all that it has started before it lets the CancelledError through.
    """

    execute: Callable[[Any, ToolUpdateCallback], Awaitable[str]]


class AgentStartEvent(BaseModel):
    type: Literal["agent_start"] = "agent_start"


class AgentEndEvent(BaseModel):
    """Always the last Agent Event. `messages` holds what this Run added.

    A reply that was followed by a Retry is not in there. After a crash there is only the
    last reply. To get every message, listen to `message_end`.
    """

    type: Literal["agent_end"] = "agent_end"
    messages: list[Message]


class TurnStartEvent(BaseModel):
    type: Literal["turn_start"] = "turn_start"


class TurnEndEvent(BaseModel):
    type: Literal["turn_end"] = "turn_end"
    message: AssistantMessage
    tool_results: list[ToolResultMessage]


class MessageStartEvent(BaseModel):
    type: Literal["message_start"] = "message_start"
    message: Message


class MessageUpdateEvent(BaseModel):
    """A new piece of the model's reply. `message` is the reply so far."""

    type: Literal["message_update"] = "message_update"
    message: AssistantMessage
    assistant_message_event: AssistantMessageEvent


class MessageEndEvent(BaseModel):
    type: Literal["message_end"] = "message_end"
    message: Message


class AutoRetryStartEvent(BaseModel):
    """A request failed. gcode now waits, and then asks the model again."""

    type: Literal["auto_retry_start"] = "auto_retry_start"
    # 1 for the first Retry
    attempt: int
    max_attempts: int
    delay_ms: int
    error_message: str


class ToolExecutionStartEvent(BaseModel):
    type: Literal["tool_execution_start"] = "tool_execution_start"
    tool_call_id: str
    tool_name: str
    args: dict[str, Any]


class ToolExecutionUpdateEvent(BaseModel):
    """The tool is still running. `partial_result` is the result so far."""

    type: Literal["tool_execution_update"] = "tool_execution_update"
    tool_call_id: str
    tool_name: str
    args: dict[str, Any]
    partial_result: str


class ToolExecutionEndEvent(BaseModel):
    type: Literal["tool_execution_end"] = "tool_execution_end"
    tool_call_id: str
    tool_name: str
    result: str
    is_error: bool


AgentEvent = (
    AgentStartEvent
    | AgentEndEvent
    | TurnStartEvent
    | TurnEndEvent
    | MessageStartEvent
    | MessageUpdateEvent
    | MessageEndEvent
    | AutoRetryStartEvent
    | ToolExecutionStartEvent
    | ToolExecutionUpdateEvent
    | ToolExecutionEndEvent
)

# The loop hands every Agent Event to a function like this
AgentEventSink = Callable[[AgentEvent], None]
