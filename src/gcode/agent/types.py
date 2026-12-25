"""The Agent Events: what the Agent layer reports while a Run is going on."""

from collections.abc import AsyncIterator, Callable
from typing import Literal

from pydantic import BaseModel

from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    Message,
    Model,
)

# The shape of the AI layer's stream(). Tests can pass in something else.
StreamFn = Callable[[Model, Context], AsyncIterator[AssistantMessageEvent]]


class AgentStartEvent(BaseModel):
    type: Literal["agent_start"] = "agent_start"


class AgentEndEvent(BaseModel):
    """Always the last Agent Event. `messages` holds all that this Run added."""

    type: Literal["agent_end"] = "agent_end"
    messages: list[Message]


class TurnStartEvent(BaseModel):
    type: Literal["turn_start"] = "turn_start"


class TurnEndEvent(BaseModel):
    type: Literal["turn_end"] = "turn_end"
    message: AssistantMessage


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


AgentEvent = (
    AgentStartEvent
    | AgentEndEvent
    | TurnStartEvent
    | TurnEndEvent
    | MessageStartEvent
    | MessageUpdateEvent
    | MessageEndEvent
)
