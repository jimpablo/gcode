"""The system prompt: tells the model who it is, and what it can do."""

from pathlib import Path

from gcode.agent.types import AgentTool


def build_system_prompt(tools: list[AgentTool], cwd: Path) -> str:
    tool_list = "\n".join(f"- {tool.name}: {tool.description}" for tool in tools)
    return f"""You are a coding assistant running inside gcode, a coding agent.
Help the user with the project in the current folder.

Available tools:
{tool_list}

Guidelines:
- Look at files with your tools instead of guessing what is in them.
- Be concise.
- Show file paths clearly.

Current folder: {cwd}"""
