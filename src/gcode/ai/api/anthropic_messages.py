"""Talks to a model in the Anthropic Messages format."""

import json
from collections.abc import AsyncIterator

from anthropic import (
    APIConnectionError,
    APIStatusError,
    AsyncAnthropic,
    Timeout,
    omit,
)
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

from gcode.ai.limits import MAX_WAIT_MS
from gcode.ai.stopwatch import Stopwatch
from gcode.ai.types import (
    AssistantContent,
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    DoneEvent,
    Effort,
    ErrorEvent,
    Message,
    Model,
    StartEvent,
    StopReason,
    TextContent,
    TextDeltaEvent,
    ThinkingContent,
    ThinkingDeltaEvent,
    Tool,
    ToolCall,
    ToolResultMessage,
    Usage,
)

STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "toolUse",
}


async def stream_anthropic_messages(
    model: Model, context: Context, effort: Effort | None
) -> AsyncIterator[AssistantMessageEvent]:
    stopwatch = Stopwatch()
    reply = AssistantMessage(
        provider=model.provider,
        api=model.api,
        model=model.id,
        started_at=stopwatch.started_at,
    )
    failure: Exception | None = None
    # Before the request, so that an abort at any time finds here what is known by then
    yield StartEvent(partial=reply)
    try:
        async for event in _read_reply(model, context, effort, reply, stopwatch):
            if event.delta:
                _record_first_token(reply, stopwatch)
            yield event
        if reply.stop_reason is None:
            raise ConnectionError("The connection closed before the reply was complete")
    except Exception as error:  # noqa: BLE001
        # Whatever went wrong, the caller gets an event and never an exception. Being
        # cancelled is not an error: that goes through, and closes the connection.
        failure = error
        reply.stop_reason = "error"
        # Some Providers repeat the key when they refuse it
        reply.error_message = str(error).replace(model.api_key, "[API key]")
    finally:
        # An abort comes by here too
        reply.duration_ms = stopwatch.elapsed_ms()
    if failure:
        yield ErrorEvent(
            message=reply,
            can_retry=_can_retry(failure),
            retry_after_ms=_read_retry_after(failure),
        )
    else:
        yield DoneEvent(message=reply)


async def _read_reply(
    model: Model,
    context: Context,
    effort: Effort | None,
    reply: AssistantMessage,
    stopwatch: Stopwatch,
) -> AsyncIterator[TextDeltaEvent | ThinkingDeltaEvent]:
    """Send the request, and fill in `reply` while the answer arrives."""
    # Some Providers start a part before the last one is complete, so each event is
    # matched to its part by number
    parts: dict[int, AssistantContent] = {}
    # The arguments of a Tool Call arrive as pieces of one JSON text
    arguments: dict[int, str] = {}

    async with AsyncAnthropic(
        api_key=model.api_key,
        base_url=model.base_url,
        # Ask only once: to ask again is up to the caller
        max_retries=0,
        # How long the server may say nothing, not how long the whole reply may take. A
        # ping counts as a sign. For connecting, keep the 5 seconds of the library.
        timeout=Timeout(MAX_WAIT_MS / 1000, connect=5),
    ) as client:
        events = await client.messages.create(
            model=model.id,
            max_tokens=model.max_tokens,
            system=context.system_prompt,
            messages=_to_api_messages(context.messages, model),
            tools=[_to_api_tool(tool) for tool in context.tools],
            output_config={"effort": effort} if effort else omit,
            stream=True,
        )
        async for event in events:
            match event.type:
                case "message_start":
                    reply.response_model = event.message.model
                    reply.response_id = event.message.id
                    _record_usage(event.message.usage, reply.usage)
                case "content_block_start":
                    part = _start_part(event)
                    if part is None:
                        continue
                    parts[event.index] = part
                    reply.content.append(part)
                    # Most Providers start with nothing, but some gateways already
                    # send the first piece here
                    if part.type == "text" and part.text:
                        yield TextDeltaEvent(delta=part.text, partial=reply)
                    elif part.type == "thinking" and part.thinking:
                        yield ThinkingDeltaEvent(delta=part.thinking, partial=reply)
                    elif part.type == "toolCall":
                        # It has no event of its own, but its name is already here
                        _record_first_token(reply, stopwatch)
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
                        _fill_in_arguments(part, json_text)
                case "message_delta":
                    _record_usage(event.usage, reply.usage)
                    reason = event.delta.stop_reason
                    if reason in STOP_REASONS:
                        reply.stop_reason = STOP_REASONS[reason]
                    elif reason:
                        raise RuntimeError(f"The model stopped early: {reason}")


def _can_retry(error: Exception) -> bool:
    """Say whether the same request may work when it is sent again.

    Never look at the text of the error: each Provider has its own words.
    """
    if isinstance(error, APIStatusError):
        # An error in the middle of a reply still has the status 200. The server had
        # accepted the request, so there is nothing wrong with it.
        return (
            error.response.is_success
            or error.status_code in (408, 409, 429)
            or error.status_code >= 500
        )
    # The last two mean that the reply just ended: between two events, or in the middle
    # of a character
    return isinstance(error, APIConnectionError | ConnectionError | UnicodeDecodeError)


def _read_retry_after(error: Exception) -> int | None:
    """Return how many milliseconds the server wants us to wait, if it says so."""
    if isinstance(error, APIStatusError):
        for name, factor in (("retry-after-ms", 1), ("retry-after", 1000)):
            value = error.response.headers.get(name, "")
            # It can also be a date, and gcode does not read that
            if value.isdecimal():
                return int(value) * factor
    return None


def _record_first_token(reply: AssistantMessage, stopwatch: Stopwatch) -> None:
    """Call this for each piece of the answer. Only the first one counts."""
    if reply.time_to_first_token_ms is None:
        reply.time_to_first_token_ms = stopwatch.elapsed_ms()


def _start_part(event: RawContentBlockStartEvent) -> AssistantContent | None:
    """Make a new part of the reply. The next events fill it in."""
    block = event.content_block
    match block.type:
        case "text":
            return TextContent(text=block.text or "")
        case "thinking":
            # The signature is None when a Provider does not sign the thinking
            return ThinkingContent(
                thinking=block.thinking or "", signature=block.signature or ""
            )
        case "redacted_thinking":
            return ThinkingContent(thinking="", signature=block.data, redacted=True)
        case "tool_use":
            return ToolCall(id=block.id, name=block.name, arguments=block.input or {})
        case _:
            # gcode does not ask for any other kind
            return None


def _fill_in_arguments(call: ToolCall, json_text: str) -> None:
    """Read the arguments. If they are broken, note why, so the model can hear it."""
    try:
        value = json.loads(json_text)
        if not isinstance(value, dict):
            raise TypeError("not a JSON object")
        # Python reads some values that cannot be sent back, such as NaN or half an
        # emoji. That would break the next request, so try it now.
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
        call.arguments = value
    except (ValueError, TypeError) as error:
        call.arguments = {}
        call.arguments_error = f"{error}\n\nReceived arguments:\n{json_text}"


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


def _to_api_messages(messages: list[Message], model: Model) -> list[MessageParam]:
    result: list[MessageParam] = []
    tool_results: list[ToolResultBlockParam] = []
    for message in _add_missing_results(messages):
        if message.role == "toolResult":
            # All Tool Results of one reply go into the same message. The first one
            # adds the message, and the others only join its list.
            if not tool_results:
                result.append({"role": "user", "content": tool_results})
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.content,
                    "is_error": message.is_error,
                }
            )
            continue
        tool_results = []
        if message.role == "user":
            result.append({"role": "user", "content": message.content})
        # A failed reply is not finished, so the model never sees it
        elif not message.failed:
            source = (message.provider, message.api, message.model)
            is_same_model = source == (model.provider, model.api, model.id)
            content = []
            for part in message.content:
                # A signature is only good for the Model that made it
                if part.type == "thinking" and not is_same_model:
                    continue
                # Some models send blank text, but Anthropic refuses to get it back
                if part.type == "text" and not part.text.strip():
                    continue
                content.append(_to_api_content(part))
            if content:
                result.append({"role": "assistant", "content": content})
    return result


def _add_missing_results(messages: list[Message]) -> list[Message]:
    """Make up a Tool Result for each Tool Call that has none.

    One is missing when gcode was killed, or broke, before it was saved. Without it, some
    Providers refuse the request.
    """
    result: list[Message] = []
    unanswered: dict[str, ToolCall] = {}
    for message in messages:
        if message.role == "toolResult":
            unanswered.pop(message.tool_call_id, None)
        else:
            # The Tool Results come right after the reply, so there are no more of them
            for call in unanswered.values():
                result.append(
                    ToolResultMessage(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        content=(
                            "gcode was stopped before this tool finished. It may have "
                            "partly run. Check what it has done before you run it "
                            "again."
                        ),
                        is_error=True,
                    )
                )
            unanswered = {}
            if message.role == "assistant":
                unanswered = {call.id: call for call in message.tool_calls}
        result.append(message)
    return result


def _to_api_content(
    part: AssistantContent,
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
