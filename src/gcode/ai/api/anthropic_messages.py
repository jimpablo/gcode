"""Talks to a model in the Anthropic Messages format."""

import json
from collections.abc import AsyncIterator

from anthropic import AsyncAnthropic
from anthropic.types import (
    MessageDeltaUsage,
    MessageParam,
    RawContentBlockStartEvent,
    RedactedThinkingBlockParam,
    TextBlockParam,
    ThinkingBlockParam,
    ToolParam,
    ToolResultBlockParam,
    ToolUseBlockParam,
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
    Tool,
    ToolCall,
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
    # Some Providers start a part before the last one is complete, so each event is
    # matched to its part by number
    parts: dict[int, TextContent | ThinkingContent | ToolCall] = {}
    # The arguments of a Tool Call arrive as pieces of one JSON text
    arguments: dict[int, str] = {}
    async with AsyncAnthropic(api_key=model.api_key, base_url=model.base_url) as client:
        events = await client.messages.create(
            model=model.id,
            max_tokens=model.max_tokens,
            system=context.system_prompt,
            messages=_to_api_messages(context.messages),
            tools=[_to_api_tool(tool) for tool in context.tools],
            stream=True,
        )
        async for event in events:
            match event.type:
                case "message_start":
                    _record_usage(event.message.usage, reply.usage)
                case "content_block_start":
                    part = _start_part(event)
                    if part:
                        parts[event.index] = part
                        reply.content.append(part)
                case "content_block_delta":
                    part = parts.get(event.index)
                    delta = event.delta
                    if part is None:
                        continue
                    if delta.type == "text_delta" and part.type == "text":
                        part.text += delta.text
                        yield TextDeltaEvent(delta=delta.text, partial=reply)
                    elif delta.type == "thinking_delta" and part.type == "thinking":
                        part.thinking += delta.thinking
                        yield ThinkingDeltaEvent(delta=delta.thinking, partial=reply)
                    elif delta.type == "signature_delta" and part.type == "thinking":
                        part.signature += delta.signature
                    elif delta.type == "input_json_delta":
                        so_far = arguments.get(event.index, "")
                        arguments[event.index] = so_far + delta.partial_json
                case "content_block_stop":
                    part = parts.get(event.index)
                    json_text = arguments.get(event.index)
                    if part and part.type == "toolCall" and json_text:
                        part.arguments = json.loads(json_text)
                case "message_delta":
                    _record_usage(event.usage, reply.usage)
                    reason = event.delta.stop_reason
                    if reason in STOP_REASONS:
                        reply.stop_reason = STOP_REASONS[reason]
                    elif reason:
                        raise RuntimeError(f"The model stopped early: {reason}")


def _start_part(
    event: RawContentBlockStartEvent,
) -> TextContent | ThinkingContent | ToolCall | None:
    """Make a new part of the reply. The next events fill it in."""
    block = event.content_block
    match block.type:
        case "text":
            return TextContent(text="")
        case "thinking":
            return ThinkingContent(thinking="", signature="")
        case "redacted_thinking":
            return ThinkingContent(thinking="", signature=block.data, redacted=True)
        case "tool_use":
            return ToolCall(id=block.id, name=block.name, arguments=block.input)
        case _:
            # gcode does not ask for any other kind
            return None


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


def _to_api_tool(tool: Tool) -> ToolParam:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.parameters.model_json_schema(),
    }


def _to_api_messages(messages: list[Message]) -> list[MessageParam]:
    result: list[MessageParam] = []
    # Tool Results wait here, because all those of one reply go into one message
    tool_results: list[ToolResultBlockParam] = []
    for message in messages:
        if message.role == "toolResult":
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.content,
                    "is_error": message.is_error,
                }
            )
            continue
        if tool_results:
            result.append({"role": "user", "content": tool_results})
            tool_results = []
        if message.role == "user":
            result.append({"role": "user", "content": message.content})
        # A failed reply is not finished, so the model never sees it
        elif message.stop_reason != "error":
            content = []
            for part in message.content:
                # The official API refuses blank text, but some models send it
                if part.type == "text" and not part.text.strip():
                    continue
                content.append(_to_api_content(part))
            if content:
                result.append({"role": "assistant", "content": content})
    if tool_results:
        result.append({"role": "user", "content": tool_results})
    return result


def _to_api_content(
    part: TextContent | ThinkingContent | ToolCall,
) -> (
    TextBlockParam | ThinkingBlockParam | RedactedThinkingBlockParam | ToolUseBlockParam
):
    match part.type:
        case "text":
            return {"type": "text", "text": part.text}
        case "thinking":
            # Some Providers refuse the request unless thinking comes back unchanged
            if part.redacted:
                return {"type": "redacted_thinking", "data": part.signature}
            return {
                "type": "thinking",
                "thinking": part.thinking,
                "signature": part.signature,
            }
        case "toolCall":
            return {
                "type": "tool_use",
                "id": part.id,
                "name": part.name,
                "input": part.arguments,
            }
