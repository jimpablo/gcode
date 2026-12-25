"""The words the AI layer uses: models, messages, and the events of one reply."""

from typing import Literal

from pydantic import BaseModel, Field

Api = Literal["anthropic-messages"]

StopReason = Literal["stop", "length", "toolUse", "error", "aborted"]


class Model(BaseModel):
    """A Model and everything needed to call it."""

    provider: str
    id: str
    api: Api
    base_url: str
    # repr=False keeps the key out of logs and error messages
    api_key: str = Field(repr=False)
    max_tokens: int


class Usage(BaseModel):
    """How many tokens one reply used."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0


class TextContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ThinkingContent(BaseModel):
    """What the model thought before it answered."""

    type: Literal["thinking"] = "thinking"
    thinking: str
    # Proves to the Provider that nobody changed the thinking
    signature: str


class UserMessage(BaseModel):
    role: Literal["user"] = "user"
    content: str


class AssistantMessage(BaseModel):
    """The model's reply, and where it came from."""

    role: Literal["assistant"] = "assistant"
    content: list[TextContent | ThinkingContent] = []
    provider: str
    api: Api
    model: str
    usage: Usage = Usage()
    # None while the reply is still arriving
    stop_reason: StopReason | None = None
    error_message: str | None = None


Message = UserMessage | AssistantMessage


class Context(BaseModel):
    """What the model gets to see."""

    messages: list[Message]


class TextDeltaEvent(BaseModel):
    """A new piece of text. `partial` is the reply so far, and it keeps growing."""

    type: Literal["text_delta"] = "text_delta"
    delta: str
    partial: AssistantMessage


class ThinkingDeltaEvent(BaseModel):
    """A new piece of thinking. `partial` is the reply so far, and it keeps growing."""

    type: Literal["thinking_delta"] = "thinking_delta"
    delta: str
    partial: AssistantMessage


class DoneEvent(BaseModel):
    """The reply is complete."""

    type: Literal["done"] = "done"
    message: AssistantMessage


class ErrorEvent(BaseModel):
    """The reply failed. `message` holds what did arrive, and the reason."""

    type: Literal["error"] = "error"
    message: AssistantMessage


# Every reply ends with exactly one DoneEvent or ErrorEvent
AssistantMessageEvent = TextDeltaEvent | ThinkingDeltaEvent | DoneEvent | ErrorEvent
