"""Print Mode: carry out one Run, print what happens, and exit."""

import sys

from gcode.ai.types import Message, Usage
from gcode.coding_agent.agent_session import AgentSession


async def run_print_mode(session: AgentSession, prompt: str) -> int:
    """Print the answer to stdout and the rest to stderr. Return the exit code."""
    exit_code = 0
    # Line breaks and spaces wait here until more text follows. Some models end their
    # text with blank lines, or send nothing else.
    waiting = ""
    async for event in session.prompt(prompt):
        if event.type == "message_update":
            update = event.assistant_message_event
            if update.type == "text_delta":
                text = waiting + update.delta
                visible = text.rstrip()
                waiting = text.removeprefix(visible)
                print(visible, end="", flush=True)
        elif event.type == "message_end" and event.message.role == "assistant":
            waiting = ""
            parts = event.message.content
            if any(part.type == "text" and part.text.strip() for part in parts):
                print(flush=True)
            if event.message.stop_reason == "error":
                print(f"Error: {event.message.error_message}", file=sys.stderr)
                exit_code = 1
        elif event.type == "tool_execution_start":
            tool = session.get_tool_definition(event.tool_name)
            # The model can ask for a tool that does not exist
            target = event.args.get(tool.shown_argument, "") if tool else ""
            print(
                f"{event.tool_name} {target} ... ", end="", file=sys.stderr, flush=True
            )
        elif event.type == "tool_execution_end":
            outcome = f"failed: {event.result}" if event.is_error else "ok"
            print(outcome, file=sys.stderr)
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
