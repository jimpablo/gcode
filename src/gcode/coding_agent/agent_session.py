"""AgentSession connects the parts. Every way of using gcode talks only to it."""

from collections.abc import AsyncIterator

from gcode.agent.agent import Agent
from gcode.agent.types import AgentEvent
from gcode.ai.stream import stream
from gcode.ai.types import Model


class AgentSession:
    def __init__(self, model: Model) -> None:
        self.model = model
        self._agent = Agent(stream)

    def prompt(self, text: str) -> AsyncIterator[AgentEvent]:
        return self._agent.prompt(text, self.model)
