"""The loop that carries out one Run. It keeps nothing between Runs."""

import asyncio
import contextlib
import math
from collections.abc import Sequence

from pydantic import BaseModel

from gcode.agent.types import (
    AgentEndEvent,
    AgentEventSink,
    AgentStartEvent,
    AgentTool,
    AutoRetryStartEvent,
    BeforeToolCall,
    MessageEndEvent,
    MessageStartEvent,
    MessageUpdateEvent,
    StreamFn,
    TakeSteeringMessage,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    TurnEndEvent,
    TurnStartEvent,
)
from gcode.ai.limits import MAX_WAIT_MS
from gcode.ai.stopwatch import Stopwatch
from gcode.ai.types import (
    AssistantMessage,
    Context,
    Effort,
    ErrorEvent,
    Message,
    Model,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

# How often gcode asks again after a request failed. The numbers are the ones of pi.
MAX_RETRIES = 3
# Each wait is twice as long as the one before: 2, 4 and 8 seconds
FIRST_RETRY_DELAY_MS = 2000


async def run_agent_loop(
    prompt: UserMessage,
    history: list[Message],
    model: Model,
    effort: Effort | None,
    stream: StreamFn,
    system_prompt: str,
    tools: Sequence[AgentTool],
    before_tool_call: BeforeToolCall | None,
    take_steering_message: TakeSteeringMessage,
    emit: AgentEventSink,
) -> None:
    """Answer the prompt. `history` holds the messages from earlier Runs.

    Every Turn gets a reply from the model and runs the tools it wants. Then one Steering
    Message can go in. The Run is over when the model wants no more tools and no message
    is waiting, or when asking it fails for good. `before_tool_call` can block a tool,
    and `emit` gets every Agent Event.

    To abort the Run, cancel the task of this loop. The loop then stops what it is
    doing and still ends the Run in order. The last reply is marked as aborted, and the
    last Agent Event is `agent_end`. When the abort stops a tool, every Tool Call still
    gets a Tool Result, and that last reply is empty: the model is not asked again.
    """
    new_messages: list[Message] = [prompt]
    emit(AgentStartEvent())
    emit(TurnStartEvent())
    emit(MessageStartEvent(message=prompt))
    emit(MessageEndEvent(message=prompt))

    while True:
        context = Context(
            system_prompt=system_prompt,
            messages=[*history, *new_messages],
            tools=tools,
        )
        reply = await _ask_with_retries(model, context, effort, stream, emit)
        tool_results: list[ToolResultMessage] = []
        for call in reply.tool_calls:
            tool_results.append(
                await _handle_tool_call(call, reply, tools, before_tool_call, emit)
            )
        emit(TurnEndEvent(message=reply, tool_results=tool_results))
        new_messages += [reply, *tool_results]
        steering_message = None
        if not reply.failed and not _is_aborted():
            steering_message = take_steering_message()
        if not tool_results and not steering_message:
            break
        emit(TurnStartEvent())
        if steering_message:
            emit(MessageStartEvent(message=steering_message))
            emit(MessageEndEvent(message=steering_message))
            new_messages.append(steering_message)

    emit(AgentEndEvent(messages=new_messages))


async def _ask_with_retries(
    model: Model,
    context: Context,
    effort: Effort | None,
    stream: StreamFn,
    emit: AgentEventSink,
) -> AssistantMessage:
    """Ask the model. When that fails and another try may help, wait and ask again.

    Only the last reply is returned, but every one of them is reported.
    """
    retries = 0
    while True:
        reply, delay_ms = await _ask_model(
            model, context, effort, stream, emit, retries
        )
        if delay_ms is None:
            return reply
        retries += 1
        emit(
            AutoRetryStartEvent(
                attempt=retries,
                max_attempts=MAX_RETRIES,
                delay_ms=delay_ms,
                error_message=reply.error_message or "",
            )
        )
        # An abort only ends the wait here. _ask_model then sees it, and does not ask.
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(delay_ms / 1000)


async def _ask_model(
    model: Model,
    context: Context,
    effort: Effort | None,
    stream: StreamFn,
    emit: AgentEventSink,
    retries: int,
) -> tuple[AssistantMessage, int | None]:
    """Get one reply from the model, and report it while it arrives.

    `retries` is how often gcode has asked before. Also return how long to wait before
    asking again, or None when this reply is the last one.
    """
    # Stays empty when the Run is aborted before the model is asked
    reply = AssistantMessage(provider=model.provider, api=model.api, model=model.id)
    started = False
    delay_ms = None
    try:
        _raise_if_aborted()
        async for event in stream(model, context, effort):
            match event.type:
                case "start":
                    reply = event.partial
                    reply.retries = retries
                    emit(MessageStartEvent(message=reply))
                    started = True
                case "done":
                    reply = event.message
                case "error":
                    reply = event.message
                    delay_ms = _retry_delay_ms(event, retries)
                    if delay_ms is None:
                        reply.error_message = _describe_last_error(event, retries)
                case _:
                    emit(
                        MessageUpdateEvent(message=reply, assistant_message_event=event)
                    )
    except asyncio.CancelledError:
        reply.stop_reason = "aborted"
    if not started:
        emit(MessageStartEvent(message=reply))
    emit(MessageEndEvent(message=reply))
    return reply, delay_ms


def _retry_delay_ms(error: ErrorEvent, retries: int) -> int | None:
    """Return how long to wait before asking again, or None to give up."""
    if not error.can_retry or retries == MAX_RETRIES:
        return None
    if error.retry_after_ms is None:
        return FIRST_RETRY_DELAY_MS * 2**retries
    if error.retry_after_ms > MAX_WAIT_MS:
        return None
    return error.retry_after_ms


def _describe_last_error(error: ErrorEvent, retries: int) -> str:
    """Return the error, with a wait that is too long and how often gcode asked."""
    text = error.message.error_message or ""
    if error.retry_after_ms is not None and error.retry_after_ms > MAX_WAIT_MS:
        hours, minutes = divmod(math.ceil(error.retry_after_ms / 60_000), 60)
        text += f" (the server asks to wait {hours} h {minutes} min)"
    if retries:
        text += f" (gcode asked {retries + 1} times)"
    return text


async def _handle_tool_call(
    call: ToolCall,
    reply: AssistantMessage,
    tools: Sequence[AgentTool],
    before_tool_call: BeforeToolCall | None,
    emit: AgentEventSink,
) -> ToolResultMessage:
    """Run the tool, report what happens, and return the Tool Result."""
    emit(
        ToolExecutionStartEvent(
            tool_call_id=call.id, tool_name=call.name, args=call.arguments
        )
    )

    def on_update(partial_result: str) -> None:
        emit(
            ToolExecutionUpdateEvent(
                tool_call_id=call.id,
                tool_name=call.name,
                args=call.arguments,
                partial_result=partial_result,
            )
        )

    stopwatch = None
    try:
        tool, arguments = await _prepare_tool(call, reply, tools, before_tool_call)
        stopwatch = Stopwatch()
        result = await tool.execute(arguments, on_update)
        is_error = False
    except asyncio.CancelledError:
        # The tool has cleaned up by now, or it has not even started
        result = "Operation aborted"
        is_error = True
    except Exception as error:  # noqa: BLE001
        # Whatever went wrong, the model hears about it and can try something else.
        # Some errors have no message, so their name has to do.
        result = str(error) or type(error).__name__
        is_error = True
    message = ToolResultMessage(
        tool_call_id=call.id, tool_name=call.name, content=result, is_error=is_error
    )
    if stopwatch:
        message.started_at = stopwatch.started_at
        message.duration_ms = stopwatch.elapsed_ms()
    emit(
        ToolExecutionEndEvent(
            tool_call_id=call.id, tool_name=call.name, result=result, is_error=is_error
        )
    )
    emit(MessageStartEvent(message=message))
    emit(MessageEndEvent(message=message))
    return message


async def _prepare_tool(
    call: ToolCall,
    reply: AssistantMessage,
    tools: Sequence[AgentTool],
    before_tool_call: BeforeToolCall | None,
) -> tuple[AgentTool, BaseModel]:
    """Find the tool and its arguments. Raise an error when it must not run."""
    _raise_if_aborted()
    if reply.stop_reason == "length":
        # Even arguments that look fine may miss their end
        raise ValueError(
            f"Tool {call.name} did not run: your reply reached the length limit, so "
            "the arguments may be cut off. Call the tool again with all of them. "
            "If they are too long for one reply, split the work into smaller steps."
        )
    tool = _find_tool(call.name, tools)
    if call.arguments_error:
        raise ValueError(f"Invalid arguments for {call.name}: {call.arguments_error}")
    arguments = tool.parameters.model_validate(call.arguments)
    if before_tool_call:
        reason = await before_tool_call(call)
        _raise_if_aborted()
        if reason is not None:
            raise PermissionError(f"Tool {call.name} was blocked: {reason}")
    return tool, arguments


def _raise_if_aborted() -> None:
    """Call this before starting something new.

    An abort cancels the loop's task. That raises CancelledError only once, in what the
    loop is doing at that moment. This raises it again for all that would come next.
    """
    if _is_aborted():
        raise asyncio.CancelledError


def _is_aborted() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _find_tool(name: str, tools: Sequence[AgentTool]) -> AgentTool:
    for tool in tools:
        if tool.name == name:
            return tool
    raise ValueError(f"Tool {name} not found")
