"""Talks to a model in the Anthropic Messages format."""

from collections.abc import AsyncIterator

from anthropic import AsyncAnthropic
from anthropic.types import (
    MessageDeltaUsage,
    MessageParam,
    TextBlockParam,
    ThinkingBlockParam,
)
from anthropic.types import Usage as ApiUsage

from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    DoneEvent,
    ErrorEvent,
    Message,
    Model,
    StopReason,
    TextContent,
    TextDeltaEvent,
    ThinkingContent,
    ThinkingDeltaEvent,
    Usage,
)

STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "toolUse",
}


async def stream_anthropic_messages(
    model: Model, context: Context
) -> AsyncIterator[AssistantMessageEvent]:
    reply = AssistantMessage(provider=model.provider, api=model.api, model=model.id)
    try:
        async for event in _read_reply(model, context, reply):
            yield event
        if reply.stop_reason is None:
            raise ConnectionError("The connection closed before the reply was complete")
    except Exception as error:  # noqa: BLE001
        # Whatever went wrong, the caller gets an event and never an exception
        reply.stop_reason = "error"
        reply.error_message = str(error)
        yield ErrorEvent(message=reply)
    else:
        yield DoneEvent(message=reply)


async def _read_reply(
    model: Model, context: Context, reply: AssistantMessage
) -> AsyncIterator[AssistantMessageEvent]:
    """Send the request, and fill in `reply` while the answer arrives."""
    async with AsyncAnthropic(api_key=model.api_key, base_url=model.base_url) as client:
        events = await client.messages.create(
            model=model.id,
            max_tokens=model.max_tokens,
            messages=_to_api_messages(context.messages),
            stream=True,
        )
        async for event in events:
            match event.type:
                case "message_start":
                    _record_usage(event.message.usage, reply.usage)
                case "content_block_start":
                    if event.content_block.type == "text":
                        reply.content.append(TextContent(text=""))
                    elif event.content_block.type == "thinking":
                        reply.content.append(ThinkingContent(thinking="", signature=""))
                case "content_block_delta":
                    delta = event.delta
                    block = reply.content[-1]
                    if delta.type == "text_delta" and block.type == "text":
                        block.text += delta.text
                        yield TextDeltaEvent(delta=delta.text, partial=reply)
                    elif delta.type == "thinking_delta" and block.type == "thinking":
                        block.thinking += delta.thinking
                        yield ThinkingDeltaEvent(delta=delta.thinking, partial=reply)
                    elif delta.type == "signature_delta" and block.type == "thinking":
                        block.signature += delta.signature
                case "message_delta":
                    _record_usage(event.usage, reply.usage)
                    reason = event.delta.stop_reason
                    if reason in STOP_REASONS:
                        reply.stop_reason = STOP_REASONS[reason]
                    elif reason:
                        raise RuntimeError(f"The model stopped early: {reason}")


def _record_usage(reported: ApiUsage | MessageDeltaUsage | None, usage: Usage) -> None:
    """Copy the token counts that are there.

    The last event has newer counts than the first one, but some Providers leave
    part of them out, or all of them.
    """
    if reported is None:
        return
    if reported.input_tokens is not None:
        usage.input = reported.input_tokens
    if reported.output_tokens is not None:
        usage.output = reported.output_tokens
    if reported.cache_read_input_tokens is not None:
        usage.cache_read = reported.cache_read_input_tokens
    if reported.cache_creation_input_tokens is not None:
        usage.cache_write = reported.cache_creation_input_tokens


def _to_api_messages(messages: list[Message]) -> list[MessageParam]:
    result: list[MessageParam] = []
    for message in messages:
        if message.role == "user":
            result.append({"role": "user", "content": message.content})
        # A failed reply is not finished, or even empty, so the model never sees it
        elif message.stop_reason != "error":
            content = [_to_api_content(part) for part in message.content]
            result.append({"role": "assistant", "content": content})
    return result


def _to_api_content(
    part: TextContent | ThinkingContent,
) -> TextBlockParam | ThinkingBlockParam:
    if part.type == "text":
        return {"type": "text", "text": part.text}
    # Some Providers refuse the request unless thinking comes back unchanged
    return {
        "type": "thinking",
        "thinking": part.thinking,
        "signature": part.signature,
    }
