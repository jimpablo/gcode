"""The loop that carries out one Run. It keeps nothing between Runs."""

import asyncio
from collections.abc import Callable, Sequence

from gcode.agent.types import (
    AgentEndEvent,
    AgentEventSink,
    AgentStartEvent,
    AgentTool,
    BeforeToolCall,
    MessageEndEvent,
    MessageStartEvent,
    MessageUpdateEvent,
    StreamFn,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    ToolUpdateCallback,
    TurnEndEvent,
    TurnStartEvent,
)
from gcode.ai.types import (
    AssistantMessage,
    Context,
    Message,
    Model,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)


async def run_agent_loop(
    prompt: UserMessage,
    history: list[Message],
    model: Model,
    stream: StreamFn,
    system_prompt: str,
    tools: Sequence[AgentTool],
    before_tool_call: BeforeToolCall | None,
    emit: AgentEventSink,
    take_steering: Callable[[], list[UserMessage]] = list,  # PROTOTYPE
) -> None:
    """Answer the prompt. `history` holds the messages from earlier Runs.

    Every Turn asks the model once and runs the tools it wants. The Run is over
    when the model wants no more tools. `before_tool_call` can block a tool, and
    `emit` gets every Agent Event.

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
        reply = await _ask_model(model, context, stream, emit)
        tool_results: list[ToolResultMessage] = []
        for call in _get_tool_calls(reply):
            tool_results.append(
                await _handle_tool_call(call, reply, tools, before_tool_call, emit)
            )
        emit(TurnEndEvent(message=reply, tool_results=tool_results))
        new_messages += [reply, *tool_results]
        # PROTOTYPE: messages the user sent during this Turn
        steering = [] if reply.failed else take_steering()
        if not tool_results and not steering:
            break
        emit(TurnStartEvent())
        for message in steering:
            emit(MessageStartEvent(message=message))
            emit(MessageEndEvent(message=message))
        new_messages += steering

    emit(AgentEndEvent(messages=new_messages))


async def _ask_model(
    model: Model, context: Context, stream: StreamFn, emit: AgentEventSink
) -> AssistantMessage:
    """Get one reply from the model, and report it while it arrives."""
    # Stays empty when the Run is aborted before anything arrives
    reply = AssistantMessage(provider=model.provider, api=model.api, model=model.id)
    started = False
    try:
        _raise_if_aborted()
        async for event in stream(model, context):
            match event.type:
                case "start":
                    reply = event.partial
                    emit(MessageStartEvent(message=reply))
                    started = True
                case "done" | "error":
                    reply = event.message
                case _:
                    emit(
                        MessageUpdateEvent(message=reply, assistant_message_event=event)
                    )
    except asyncio.CancelledError:
        reply.stop_reason = "aborted"
    if not started:
        emit(MessageStartEvent(message=reply))
    emit(MessageEndEvent(message=reply))
    return reply


def _get_tool_calls(reply: AssistantMessage) -> list[ToolCall]:
    # A failed reply may stop in the middle of a Tool Call, so none of them count
    if reply.failed:
        return []
    return [part for part in reply.content if part.type == "toolCall"]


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

    try:
        result = await _run_tool(call, reply, tools, before_tool_call, on_update)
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
    emit(
        ToolExecutionEndEvent(
            tool_call_id=call.id, tool_name=call.name, result=result, is_error=is_error
        )
    )
    message = ToolResultMessage(tool_call_id=call.id, content=result, is_error=is_error)
    emit(MessageStartEvent(message=message))
    emit(MessageEndEvent(message=message))
    return message


async def _run_tool(
    call: ToolCall,
    reply: AssistantMessage,
    tools: Sequence[AgentTool],
    before_tool_call: BeforeToolCall | None,
    on_update: ToolUpdateCallback,
) -> str:
    """Run the tool, unless something is wrong with the call or it is blocked."""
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
    return await tool.execute(arguments, on_update)


def _raise_if_aborted() -> None:
    """Call this before starting something new.

    An abort cancels the loop's task. That raises CancelledError only once, in what the
    loop is doing at that moment. This raises it again for all that would come next.
    """
    task = asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError


def _find_tool(name: str, tools: Sequence[AgentTool]) -> AgentTool:
    for tool in tools:
        if tool.name == name:
            return tool
    raise ValueError(f"Tool {name} not found")
