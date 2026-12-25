"""The loop that carries out one Run. It keeps nothing between Runs."""

import asyncio
from collections.abc import AsyncIterator, Sequence

from gcode.agent.types import (
    AgentEndEvent,
    AgentEvent,
    AgentStartEvent,
    AgentTool,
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


async def agent_loop(
    prompt: UserMessage,
    history: list[Message],
    model: Model,
    stream: StreamFn,
    system_prompt: str,
    tools: Sequence[AgentTool],
) -> AsyncIterator[AgentEvent]:
    """Answer the prompt. `history` holds the messages from earlier Runs.

    Every Turn asks the model once and runs the tools it wants. The Run is over
    when the model wants no more tools.
    """
    new_messages: list[Message] = [prompt]
    yield AgentStartEvent()
    yield TurnStartEvent()
    yield MessageStartEvent(message=prompt)
    yield MessageEndEvent(message=prompt)

    while True:
        context = Context(
            system_prompt=system_prompt,
            messages=[*history, *new_messages],
            tools=tools,
        )
        started = False
        async for event in stream(model, context):
            if event.type == "done" or event.type == "error":
                reply = event.message
                if not started:
                    yield MessageStartEvent(message=reply)
                yield MessageEndEvent(message=reply)
            else:
                if not started:
                    yield MessageStartEvent(message=event.partial)
                    started = True
                yield MessageUpdateEvent(
                    message=event.partial, assistant_message_event=event
                )

        tool_results: list[ToolResultMessage] = []
        for call in _get_tool_calls(reply):
            async for event in _handle_tool_call(call, tools, tool_results):
                yield event
        yield TurnEndEvent(message=reply, tool_results=tool_results)
        new_messages += [reply, *tool_results]
        if not tool_results:
            break
        yield TurnStartEvent()

    yield AgentEndEvent(messages=new_messages)


def _get_tool_calls(reply: AssistantMessage) -> list[ToolCall]:
    # A failed reply may stop in the middle of a Tool Call, so none of them count
    if reply.stop_reason == "error":
        return []
    return [part for part in reply.content if part.type == "toolCall"]


async def _handle_tool_call(
    call: ToolCall, tools: Sequence[AgentTool], tool_results: list[ToolResultMessage]
) -> AsyncIterator[AgentEvent]:
    """Run the tool, report what happens, and add the outcome to `tool_results`."""
    yield ToolExecutionStartEvent(
        tool_call_id=call.id, tool_name=call.name, args=call.arguments
    )

    # The tool runs on the side and puts its progress in a queue, so the progress
    # can be passed on while the tool is still busy. None says that it is finished.
    updates: asyncio.Queue[str | None] = asyncio.Queue()
    task = asyncio.create_task(_run_tool(call, tools, updates.put_nowait))
    task.add_done_callback(lambda _: updates.put_nowait(None))
    while True:
        partial_result = await updates.get()
        if partial_result is None:
            break
        yield ToolExecutionUpdateEvent(
            tool_call_id=call.id,
            tool_name=call.name,
            args=call.arguments,
            partial_result=partial_result,
        )

    try:
        result = await task
        is_error = False
    except Exception as error:  # noqa: BLE001
        # Whatever went wrong, the model hears about it and can try something else.
        # Some errors have no message, so their name has to do.
        result = str(error) or type(error).__name__
        is_error = True
    yield ToolExecutionEndEvent(
        tool_call_id=call.id, tool_name=call.name, result=result, is_error=is_error
    )
    message = ToolResultMessage(tool_call_id=call.id, content=result, is_error=is_error)
    yield MessageStartEvent(message=message)
    yield MessageEndEvent(message=message)
    tool_results.append(message)


async def _run_tool(
    call: ToolCall, tools: Sequence[AgentTool], on_update: ToolUpdateCallback
) -> str:
    """Find the tool, check the arguments, and run it."""
    for tool in tools:
        if tool.name == call.name:
            arguments = tool.parameters.model_validate(call.arguments)
            return await tool.execute(arguments, on_update)
    raise ValueError(f"Tool {call.name} not found")
