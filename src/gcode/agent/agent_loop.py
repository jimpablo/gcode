"""The loop that carries out one Run. It keeps nothing between Runs."""

from collections.abc import AsyncIterator

from gcode.agent.types import (
    AgentEndEvent,
    AgentEvent,
    AgentStartEvent,
    MessageEndEvent,
    MessageStartEvent,
    MessageUpdateEvent,
    StreamFn,
    TurnEndEvent,
    TurnStartEvent,
)
from gcode.ai.types import Context, Message, Model, UserMessage


async def agent_loop(
    prompt: UserMessage, history: list[Message], model: Model, stream: StreamFn
) -> AsyncIterator[AgentEvent]:
    """Answer the prompt. `history` holds the messages from earlier Runs."""
    yield AgentStartEvent()
    yield TurnStartEvent()
    yield MessageStartEvent(message=prompt)
    yield MessageEndEvent(message=prompt)

    started = False
    async for event in stream(model, Context(messages=[*history, prompt])):
        if event.type == "done" or event.type == "error":
            reply = event.message
            if not started:
                yield MessageStartEvent(message=reply)
            yield MessageEndEvent(message=reply)
            yield TurnEndEvent(message=reply)
            yield AgentEndEvent(messages=[prompt, reply])
        else:
            if not started:
                yield MessageStartEvent(message=event.partial)
                started = True
            yield MessageUpdateEvent(
                message=event.partial, assistant_message_event=event
            )
