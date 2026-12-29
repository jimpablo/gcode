"""The way into the AI layer."""

import asyncio
from collections.abc import AsyncIterator, Callable

from gcode.ai.types import AssistantMessageEvent, Context, Effort, Model


async def stream(
    model: Model, context: Context, effort: Effort | None
) -> AsyncIterator[AssistantMessageEvent]:
    """Ask the model, and hand over its reply piece by piece."""
    match model.api:
        case "anthropic-messages":
            # In a thread, so that the screen and the keys go on
            ask = await asyncio.to_thread(_load_anthropic_messages)
            async for event in ask(model, context, effort):
                yield event


def _load_anthropic_messages() -> Callable[
    [Model, Context, Effort | None], AsyncIterator[AssistantMessageEvent]
]:
    # Importing the anthropic library takes most of a second, so wait until it is
    # needed. This keeps `gcode --help` and config errors fast.
    from gcode.ai.api.anthropic_messages import stream_anthropic_messages

    return stream_anthropic_messages
