"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent, AgentEventSink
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
        self._agent = Agent(stream, self._system_prompt, self._tools)
        self._agent.subscribe(self._handle_event)
        self._listeners: list[AgentEventSink] = []

    def subscribe(self, listener: AgentEventSink) -> None:
        """Call `listener` with every Agent Event. It has to be quick."""
        self._listeners.append(listener)

    async def prompt(self, text: str) -> None:
        """Carry out one Run, and save it in the Session while it happens."""
        self._session_manager.start_run(self.model, self._system_prompt, self._tools)
        try:
            await self._agent.prompt(text, self.model)
        except Exception as error:
            self._session_manager.save_crash(error)
            raise

    def abort(self) -> None:
        """Stop the current Run, if there is one."""
        self._agent.abort()

    def _handle_event(self, event: AgentEvent) -> None:
        # Save first, so that nobody sees more than the Session holds
        self._session_manager.save_event(event)
        for listener in self._listeners:
            listener(event)
