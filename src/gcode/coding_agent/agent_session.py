"""AgentSession connects the parts. Every way of using gcode talks only to it.

Every Agent Event comes through here. It goes on to the screens, and AgentSession decides
what of it belongs in the Session.
"""

from pathlib import Path

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent, AgentEventSink
from gcode.ai.stream import stream
from gcode.ai.types import Effort, Message, Model
from gcode.coding_agent.context_files import load_context_files
from gcode.coding_agent.session_manager import SessionManager
from gcode.coding_agent.skills import expand_skill_message, load_skills
from gcode.coding_agent.system_prompt import build_system_prompt
from gcode.coding_agent.tools.bash import create_bash_tool
from gcode.coding_agent.tools.edit import create_edit_tool
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.tools.write import create_write_tool


class AgentSession:
    def __init__(
        self,
        model: Model,
        effort: Effort | None,
        cwd: Path,
        session_manager: SessionManager,
    ) -> None:
        # Both can be changed. The new one counts from the next Run on.
        self.model = model
        self.effort = effort
        self._session_manager = session_manager
        self.tools = [
            create_read_tool(cwd),
            create_write_tool(cwd),
            create_edit_tool(cwd),
            create_bash_tool(cwd, session_manager.create_output_file),
        ]
        context_files = load_context_files(cwd)
        self.skills, self.warnings = load_skills(cwd)
        self._system_prompt = build_system_prompt(
            self.tools, cwd, context_files, self.skills
        )
        self._agent = Agent(
            stream,
            self._system_prompt,
            self.tools,
            messages=session_manager.messages,
            prepare_user_message=lambda text: expand_skill_message(text, self.skills),
        )
        self._agent.subscribe(self._handle_agent_event)
        self._listeners: list[AgentEventSink] = []

    @property
    def messages(self) -> list[Message]:
        """The conversation so far."""
        return self._agent.messages

    @property
    def session_id(self) -> str | None:
        """The ID for gcode -r. None before the first Run."""
        return self._session_manager.session_id

    @property
    def is_running(self) -> bool:
        """True while a Run is going on. Only the Agent knows, so ask here every time."""
        return self._agent.is_running

    @property
    def steering_messages(self) -> list[str]:
        """The Steering Messages that wait for the end of a Turn."""
        return self._agent.steering_messages

    def subscribe(self, listener: AgentEventSink) -> None:
        """Call `listener` with every Agent Event. It has to be quick: the Run waits."""
        self._listeners.append(listener)

    async def prompt(self, text: str) -> None:
        """Send a user message. It joins the current Run, or else starts a new one.

        A new Run is saved in the Session while it happens, and this waits for its end.
        When the message joins a Run, this returns at once.
        """
        if self._agent.steer(text):
            return
        self._session_manager.start_run(
            self.model, self.effort, self._system_prompt, self.tools
        )
        await self._agent.prompt(text, self.model, self.effort)

    def take_back_steering_messages(self) -> list[str]:
        """Return the messages that did not go in before their Run ended. Only once."""
        return self._agent.take_back_steering_messages()

    def abort(self) -> None:
        """Stop the current Run, if there is one."""
        self._agent.abort()

    def _handle_agent_event(self, event: AgentEvent) -> None:
        try:
            for listener in self._listeners:
                listener(event)
        finally:
            # Even when a screen has a bug, the Session misses nothing
            if event.type == "message_end":
                self._session_manager.append_message(event.message)
            elif event.type == "agent_end":
                reply = event.messages[-1]
                assert reply.role == "assistant"
                self._session_manager.end_run(reply.stop_reason, reply.error_message)
