"""The words the AI layer uses: models, messages, tools, and the events of one reply."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field

Api = Literal["anthropic-messages"]

# "crashed" never comes from a model: a bug in gcode broke the Run
StopReason = Literal["stop", "length", "toolUse", "error", "aborted", "crashed"]

# How hard the model should think. Where it can also be None, the Provider decides.
Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: tuple[Effort, ...] = get_args(Effort)


class Model(BaseModel):
    """A Model and everything needed to call it."""

    provider: str
    id: str
    api: Api
    base_url: str
    # repr=False hides the key when a Model is printed
    api_key: str = Field(repr=False)
    max_tokens: int

    @property
    def name(self) -> str:
        """What the user calls it, such as deepseek/deepseek-flash."""
        return f"{self.provider}/{self.id}"


class Usage(BaseModel):
    """How many tokens one reply used."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def total(self) -> int:
        """All tokens that were sent and received."""
        return self.input + self.output + self.cache_read + self.cache_write


class TextContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ThinkingContent(BaseModel):
    """What the model thought before it answered."""

    type: Literal["thinking"] = "thinking"
    thinking: str
    # Proves to the Provider that nobody changed the thinking
    signature: str
    # The Provider encrypted this part: `thinking` is empty, `signature` has the data
    redacted: bool = False


class ToolCall(BaseModel):
    """The model asks for a tool. It cannot run the tool itself."""

    type: Literal["toolCall"] = "toolCall"
    id: str
    name: str
    arguments: dict[str, Any]
    # Set when the model did not send a valid JSON object. Says what is wrong with it,
    # and what the model sent. `arguments` is then empty.
    arguments_error: str | None = None


AssistantContent = TextContent | ThinkingContent | ToolCall


class UserMessage(BaseModel):
    role: Literal["user"] = "user"
    content: str


class AssistantMessage(BaseModel):
    """The model's reply, and where it came from."""

    role: Literal["assistant"] = "assistant"
    content: list[AssistantContent] = []
    provider: str
    api: Api
    model: str
    # What the Provider says: which model really answered, and its id for this reply
    response_model: str | None = None
    response_id: str | None = None
    # How often the same request had been sent before: 0 for the first try. Whoever asks
    # counts it. None when the model was not asked.
    retries: int | None = None
    # When gcode began to ask, and how long it took from there
    started_at: datetime | None = None
    duration_ms: int | None = None
    # Until the first piece of thinking, text or a Tool Call
    time_to_first_token_ms: int | None = None
    usage: Usage = Usage()
    # None while the reply is still arriving
    stop_reason: StopReason | None = None
    error_message: str | None = None

    @property
    def failed(self) -> bool:
        """True when the reply broke off, but not when it only got too long."""
        return self.stop_reason in ("error", "aborted", "crashed")

    @property
    def tool_calls(self) -> list[ToolCall]:
        """The Tool Calls that need a Tool Result."""
        # A failed reply may stop in the middle of a Tool Call, so none of them count
        if self.failed:
            return []
        return [part for part in self.content if part.type == "toolCall"]


class ToolResultMessage(BaseModel):
    """What came out of a Tool Call, good or bad."""

    role: Literal["toolResult"] = "toolResult"
    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool
    # Both are None when the tool did not run, for example because it was blocked
    started_at: datetime | None = None
    duration_ms: int | None = None


Message = UserMessage | AssistantMessage | ToolResultMessage


class Tool(BaseModel):
    """What the model has to know about a tool to ask for it."""

    name: str
    description: str
    # A Pydantic model that describes the arguments
    parameters: type[BaseModel]


class Context(BaseModel):
    """What the model gets to see."""

    system_prompt: str
    messages: list[Message]
    # Not a list, so that the type checker also accepts a list of some kind of Tool
    tools: Sequence[Tool]


class StartEvent(BaseModel):
    """gcode is about to ask. `partial` is still empty, and it keeps growing."""

    type: Literal["start"] = "start"
    partial: AssistantMessage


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
    # True when the same request may work if it is sent again
    can_retry: bool
    # How long the server wants us to wait before that. None when it does not say.
    retry_after_ms: int | None = None


# Every reply begins with a StartEvent, and ends with exactly one DoneEvent or ErrorEvent.
# Only an aborted one just stops.
AssistantMessageEvent = (
    StartEvent | TextDeltaEvent | ThinkingDeltaEvent | DoneEvent | ErrorEvent
)
