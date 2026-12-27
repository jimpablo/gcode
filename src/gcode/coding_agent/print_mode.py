"""Print Mode: carry out one Run, print the final answer, and exit."""

import asyncio
import os
import signal
import sys

from gcode.agent.types import AgentEvent
from gcode.ai.types import AssistantMessage
from gcode.coding_agent.agent_session import AgentSession


async def run_print_mode(session: AgentSession, prompt: str) -> int:
    """Print the model's last reply, or what went wrong. Return the exit code."""
    stopped_by = 0

    def stop(number: int) -> None:
        nonlocal stopped_by
        # The second Ctrl+C means: do not wait for the cleanup
        if stopped_by and number == signal.SIGINT:
            os._exit(130)
        stopped_by = number
        session.abort()

    # Ctrl+C, another program that wants gcode to end, and a closed terminal window
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        # nohup lets gcode ignore the closed window. Keep it that way.
        if signal.getsignal(number) != signal.SIG_IGN:
            asyncio.get_running_loop().add_signal_handler(number, stop, number)

    reply: AssistantMessage | None = None

    def listen(event: AgentEvent) -> None:
        nonlocal reply
        # Each reply replaces the one before it, so the last one stays
        if event.type == "message_end" and event.message.role == "assistant":
            reply = event.message

    session.subscribe(listen)
    await session.prompt(prompt)
    assert reply is not None

    if reply.stop_reason == "aborted":
        # Programs usually return this number after a signal
        return 128 + stopped_by
    if reply.stop_reason == "error":
        print(f"Error: {reply.error_message}", file=sys.stderr)
        return 1
    for part in reply.content:
        if part.type == "text":
            print(part.text)
    if reply.stop_reason == "length":
        print(
            "Error: The answer was cut off because it got too long. "
            "To allow longer ones, raise maxTokens in models.json.",
            file=sys.stderr,
        )
        return 1
    return 0
