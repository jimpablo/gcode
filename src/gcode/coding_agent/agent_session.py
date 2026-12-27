"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from collections.abc import AsyncIterator
from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import Model
from gcode.coding_agent.context_files import load_context_files
from gcode.coding_agent.system_prompt import build_system_prompt
from gcode.coding_agent.tools.bash import create_bash_tool
from gcode.coding_agent.tools.edit import create_edit_tool
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.tools.write import create_write_tool


class AgentSession:
    def __init__(self, model: Model, cwd: Path) -> None:
        self.model = model
        tools = [
            create_read_tool(cwd),
            create_write_tool(cwd),
            create_edit_tool(cwd),
            create_bash_tool(cwd),
        ]
        system_prompt = build_system_prompt(tools, cwd, load_context_files(cwd))
        self._agent = Agent(stream, system_prompt, tools)

    def prompt(self, text: str) -> AsyncIterator[AgentEvent]:
        return self._agent.prompt(text, self.model)

    def abort(self) -> None:
        """Stop the current Run, if there is one."""
        self._agent.abort()
