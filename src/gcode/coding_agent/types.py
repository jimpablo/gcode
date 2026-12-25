"""The words the Coding Agent layer uses: tools that introduce themselves."""

from gcode.agent.types import AgentTool


class ToolDefinition(AgentTool):
    """A tool that introduces itself, to the model and to the user."""

    # Rules for the model. They go into the system prompt.
    prompt_guidelines: list[str]
    # Which argument the user sees while the tool runs. "path" gives "read hello.py".
    shown_argument: str
