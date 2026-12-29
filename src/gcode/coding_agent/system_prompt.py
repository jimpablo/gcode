"""The system prompt: who the model is, what it can do, the user's rules and Skills."""

from pathlib import Path
from xml.sax.saxutils import escape

from gcode.coding_agent.context_files import ContextFile
from gcode.coding_agent.skills import Skill
from gcode.coding_agent.types import ToolDefinition


def build_system_prompt(
    tools: list[ToolDefinition],
    cwd: Path,
    context_files: list[ContextFile],
    skills: list[Skill],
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
    visible_skills = [skill for skill in skills if not skill.disable_model_invocation]
    if visible_skills:
        prompt += _format_skills(visible_skills)
    return prompt


def _format_skills(skills: list[Skill]) -> str:
    lines = [
        "\n\nThe following skills provide specialized instructions for specific tasks.",
        "Use the read tool to load a skill's file when the task matches its description.",
        "A relative path in a skill, such as scripts/run.py, starts at the folder of its SKILL.md, not at the current folder. Use absolute paths in tool calls.",
        "",
        "<available_skills>",
    ]
    for skill in skills:
        lines += [
            "  <skill>",
            f"    <name>{escape(skill.name)}</name>",
            f"    <description>{escape(skill.description)}</description>",
            f"    <location>{escape(str(skill.path))}</location>",
            "  </skill>",
        ]
    lines.append("</available_skills>")
    return "\n".join(lines)
