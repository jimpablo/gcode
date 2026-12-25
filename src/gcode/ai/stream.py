"""The way into the AI layer."""

from collections.abc import AsyncIterator

from gcode.ai.types import AssistantMessageEvent, Context, Model


def stream(model: Model, context: Context) -> AsyncIterator[AssistantMessageEvent]:
    """Ask the model, and hand over its reply piece by piece."""
    match model.api:
        case "anthropic-messages":
            # Importing the anthropic library takes most of a second, so wait until
            # it is needed. This keeps `gcode --help` and config errors fast.
            from gcode.ai.api.anthropic_messages import stream_anthropic_messages

            return stream_anthropic_messages(model, context)
