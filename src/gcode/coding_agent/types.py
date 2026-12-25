"""The words the Coding Agent layer uses: tools that bring their own rules."""

from gcode.agent.types import AgentTool


class ToolDefinition(AgentTool):
    """A tool that also tells the model how to use it well."""

    # Rules for the model. They go into the system prompt.
    prompt_guidelines: list[str]
