"""The system prompt: who the model is, what it can do, and the user's rules."""

from pathlib import Path

from gcode.coding_agent.context_files import ContextFile
from gcode.coding_agent.types import ToolDefinition


def build_system_prompt(
    tools: list[ToolDefinition], cwd: Path, context_files: list[ContextFile]
) -> str:
    tool_list = "\n".join(f"- {tool.name}: {tool.description}" for tool in tools)
    rules = []
    for tool in tools:
        rules += tool.prompt_guidelines
    tool_guidelines = "\n".join(f"- {rule}" for rule in rules)
    prompt = f"""You are a coding assistant running inside gcode, a coding agent.
Help the user with the project in the current folder.

Available tools:
{tool_list}

Guidelines:
{tool_guidelines}
- Be concise.
- Show file paths clearly.

Current folder: {cwd}"""
    if context_files:
        prompt += "\n\nProject-specific instructions and guidelines:"
    for file in context_files:
        prompt += f"""

<project_instructions path="{file.path}">
{file.text}
</project_instructions>"""
    return prompt
