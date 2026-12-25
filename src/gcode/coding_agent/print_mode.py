"""Print Mode: carry out one Run, print the final answer, and exit."""

import sys

from gcode.coding_agent.agent_session import AgentSession


async def run_print_mode(session: AgentSession, prompt: str) -> int:
    """Print the model's last reply, or what went wrong. Return the exit code."""
    async for event in session.prompt(prompt):
        # Each reply replaces the one before it, so the last one stays
        if event.type == "message_end" and event.message.role == "assistant":
            reply = event.message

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
