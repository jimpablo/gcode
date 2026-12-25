"""Print Mode: carry out one Run, print what happens, and exit."""

import sys

from gcode.ai.types import Message, Usage
from gcode.coding_agent.agent_session import AgentSession


async def run_print_mode(session: AgentSession, prompt: str) -> int:
    """Print the answer to stdout and the rest to stderr. Return the exit code."""
    exit_code = 0
    async for event in session.prompt(prompt):
        if event.type == "message_update":
            update = event.assistant_message_event
            if update.type == "text_delta":
                print(update.delta, end="", flush=True)
        elif event.type == "message_end" and event.message.role == "assistant":
            if any(part.type == "text" for part in event.message.content):
                print(flush=True)
            if event.message.stop_reason == "error":
                print(f"Error: {event.message.error_message}", file=sys.stderr)
                exit_code = 1
        elif event.type == "agent_end":
            print(_describe_usage(event.messages), file=sys.stderr)
    return exit_code


def _describe_usage(messages: list[Message]) -> str:
    """Add up the tokens of every reply in the Run."""
    total = Usage()
    for message in messages:
        if message.role == "assistant":
            total.input += message.usage.input
            total.output += message.usage.output
            total.cache_read += message.usage.cache_read
            total.cache_write += message.usage.cache_write
    return (
        f"Tokens: {total.input} input, {total.output} output, "
        f"{total.cache_read} cache read, {total.cache_write} cache write"
    )
