"""The system prompt: tells the model who it is, and what it can do."""

from pathlib import Path

from gcode.coding_agent.types import ToolDefinition


def build_system_prompt(tools: list[ToolDefinition], cwd: Path) -> str:
    tool_list = "\n".join(f"- {tool.name}: {tool.description}" for tool in tools)
    rules = []
    for tool in tools:
        rules += tool.prompt_guidelines
    tool_guidelines = "\n".join(f"- {rule}" for rule in rules)
    return f"""You are a coding assistant running inside gcode, a coding agent.
Help the user with the project in the current folder.

Available tools:
{tool_list}

Guidelines:
{tool_guidelines}
- Be concise.
- Show file paths clearly.

Current folder: {cwd}"""
