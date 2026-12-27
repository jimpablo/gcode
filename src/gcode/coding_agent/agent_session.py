"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from collections.abc import AsyncIterator
from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import Model
from gcode.coding_agent.context_files import load_context_files
from gcode.coding_agent.session_manager import SessionManager
from gcode.coding_agent.system_prompt import build_system_prompt
from gcode.coding_agent.tools.bash import create_bash_tool
from gcode.coding_agent.tools.edit import create_edit_tool
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.tools.write import create_write_tool


class AgentSession:
    def __init__(
        self, model: Model, cwd: Path, session_manager: SessionManager
    ) -> None:
        self.model = model
        self._session_manager = session_manager
        self._tools = [
            create_read_tool(cwd),
            create_write_tool(cwd),
            create_edit_tool(cwd),
            create_bash_tool(cwd),
        ]
        context_files = load_context_files(cwd)
        self._system_prompt = build_system_prompt(self._tools, cwd, context_files)
        self._agent = Agent(
            stream,
            self._system_prompt,
            self._tools,
            on_event=self._save_event,
            on_crash=session_manager.save_crash,
        )

    def prompt(self, text: str) -> AsyncIterator[AgentEvent]:
        """Start a Run. It is saved in the Session while it happens."""
        return self._agent.prompt(text, self.model)

    def abort(self) -> None:
        """Stop the current Run, if there is one."""
        self._agent.abort()

    def _save_event(self, event: AgentEvent) -> None:
        if event.type == "agent_start":
            self._session_manager.start_run(
                self.model, self._system_prompt, self._tools
            )
        else:
            self._session_manager.save_event(event)
