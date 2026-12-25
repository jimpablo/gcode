"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from collections.abc import AsyncIterator
from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import Model
from gcode.coding_agent.system_prompt import build_system_prompt
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.types import ToolDefinition


class AgentSession:
    def __init__(self, model: Model, cwd: Path) -> None:
        self.model = model
        tools = [create_read_tool(cwd)]
        self._tools = {tool.name: tool for tool in tools}
        self._agent = Agent(stream, build_system_prompt(tools, cwd), tools)

    def get_tool_definition(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def prompt(self, text: str) -> AsyncIterator[AgentEvent]:
        return self._agent.prompt(text, self.model)
