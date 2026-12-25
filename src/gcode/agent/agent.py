"""The Agent remembers the conversation and starts Runs."""

from collections.abc import AsyncIterator, Sequence

from gcode.agent.agent_loop import agent_loop
from gcode.agent.types import AgentEvent, AgentTool, BeforeToolCall, StreamFn
from gcode.ai.types import Message, Model, UserMessage


class Agent:
    # `tools` is a Sequence, so that a list of some kind of AgentTool fits too
    def __init__(
        self,
        stream: StreamFn,
        system_prompt: str,
        tools: Sequence[AgentTool],
        before_tool_call: BeforeToolCall | None = None,
    ) -> None:
        self.messages: list[Message] = []
        self._stream = stream
        self._system_prompt = system_prompt
        self._tools = tools
        self._before_tool_call = before_tool_call

    async def prompt(self, text: str, model: Model) -> AsyncIterator[AgentEvent]:
        """Start a Run, and report everything that happens in it."""
        prompt = UserMessage(content=text)
        async for event in agent_loop(
            prompt,
            self.messages,
            model,
            self._stream,
            self._system_prompt,
            self._tools,
            self._before_tool_call,
        ):
            if event.type == "agent_end":
                self.messages.extend(event.messages)
            yield event
