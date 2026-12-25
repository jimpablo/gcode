"""The Agent remembers the conversation and starts Runs."""

from collections.abc import AsyncIterator

from gcode.agent.agent_loop import agent_loop
from gcode.agent.types import AgentEvent, StreamFn
from gcode.ai.types import Message, Model, UserMessage


class Agent:
    def __init__(self, stream: StreamFn) -> None:
        self.messages: list[Message] = []
        self._stream = stream

    async def prompt(self, text: str, model: Model) -> AsyncIterator[AgentEvent]:
        """Start a Run, and report everything that happens in it."""
        prompt = UserMessage(content=text)
        async for event in agent_loop(prompt, self.messages, model, self._stream):
            if event.type == "agent_end":
                self.messages.extend(event.messages)
            yield event
