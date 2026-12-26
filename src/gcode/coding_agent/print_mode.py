"""Print Mode: carry out one Run, print the final answer, and exit."""

import asyncio
import contextlib
import os
import signal
import sys

from gcode.coding_agent.agent_session import AgentSession


async def run_print_mode(session: AgentSession, prompt: str) -> int:
    """Print the model's last reply, or what went wrong. Return the exit code."""
    stopped_by = 0

    def on_signal(number: int, _: object) -> None:
        nonlocal stopped_by
        # When gcode is already stopping, Ctrl+C means: do not wait for the cleanup
        if stopped_by and number == signal.SIGINT:
            os._exit(130)
        stopped_by = number
        # A stuck gcode never gets to the cleanup. Then the system ends it after 5 seconds.
        signal.alarm(5)

    # Ctrl+C, another program that wants gcode to end, and a closed terminal window
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        # nohup lets gcode ignore the closed window. Keep it that way.
        if signal.getsignal(number) != signal.SIG_IGN:
            # Both are called. asyncio calls `abort` as soon as gcode has time for it, and
            # Python calls `on_signal` right away, even when gcode is stuck. The order
            # matters: asyncio sets a handler of its own first, and the last one stays.
            asyncio.get_running_loop().add_signal_handler(number, session.abort)
            signal.signal(number, on_signal)

    async for event in session.prompt(prompt):
        # Each reply replaces the one before it, so the last one stays
        if event.type == "message_end" and event.message.role == "assistant":
            reply = event.message

    if reply.stop_reason == "aborted":
        # Maybe nobody can read this any more, because the window is closed. print() would
        # try again when Python ends, and that would change the exit code.
        with contextlib.suppress(OSError):
            os.write(sys.stderr.fileno(), b"Stopped.\n")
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
