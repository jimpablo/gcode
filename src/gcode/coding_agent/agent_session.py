"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from collections.abc import AsyncIterator
from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import Model
from gcode.coding_agent.context_files import load_context_files
from gcode.coding_agent.session_file import SessionError, SessionFile
from gcode.coding_agent.system_prompt import build_system_prompt
from gcode.coding_agent.tools.bash import create_bash_tool
from gcode.coding_agent.tools.edit import create_edit_tool
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.tools.write import create_write_tool


class AgentSession:
    def __init__(self, model: Model, cwd: Path, session_file: SessionFile) -> None:
        self.model = model
        self._session_file = session_file
        self._tools = [
            create_read_tool(cwd),
            create_write_tool(cwd),
            create_edit_tool(cwd),
            create_bash_tool(cwd),
        ]
        context_files = load_context_files(cwd)
        self._system_prompt = build_system_prompt(self._tools, cwd, context_files)
        self._agent = Agent(
            stream, self._system_prompt, self._tools, on_event=session_file.save_event
        )

    async def prompt(self, text: str) -> AsyncIterator[AgentEvent]:
        """Start a Run, and save it in the Session while it happens."""
        self._session_file.start_run(self.model, self._system_prompt, self._tools)
        try:
            async for event in self._agent.prompt(text, self.model):
                yield event
        except SessionError:
            # Nothing more can be saved
            raise
        except Exception as error:
            self._session_file.save_crash(error)
            raise

    def abort(self) -> None:
        """Stop the current Run, if there is one."""
        self._agent.abort()
