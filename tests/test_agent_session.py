"""Listen to AgentSession like a screen does, with a made-up model."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from faux import Faux

from gcode.agent.types import AgentEvent
from gcode.coding_agent import agent_session
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.session_manager import SessionManager


@pytest.fixture
def session(
    faux: Faux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AgentSession:
    monkeypatch.setenv("GCODE_HOME", str(tmp_path))
    monkeypatch.setattr(agent_session, "stream", faux.stream)
    return AgentSession(faux.model, tmp_path, SessionManager(tmp_path, "interactive"))


def read_lines(settings: Path) -> list[dict[str, Any]]:
    """Return all lines of the only Session file."""
    (path,) = settings.glob("sessions/*/*.jsonl")
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").split("\n")[:-1]
    ]


def read_messages(settings: Path) -> list[dict[str, Any]]:
    """Return the messages in the only Session file."""
    lines = read_lines(settings)
    return [line["message"] for line in lines if line["type"] == "message"]


def test_a_screen_hears_the_whole_run(faux: Faux, session: AgentSession):
    events: list[AgentEvent] = []
    faux.say("Hel", "lo")
    session.subscribe(events.append)

    asyncio.run(session.prompt("Say hi"))

    assert [event.type for event in events] == [
        "agent_start",
        "turn_start",
        "message_start",
        "message_end",
        "message_start",
        "message_update",
        "message_update",
        "message_end",
        "turn_end",
        "agent_end",
    ]


def test_a_bug_in_a_screen_loses_no_message(
    faux: Faux, session: AgentSession, tmp_path: Path
):
    def broken_screen(event: AgentEvent) -> None:
        if event.type == "message_end" and event.message.role == "user":
            raise KeyError("oops")

    session.subscribe(broken_screen)

    asyncio.run(session.prompt("Say hi"))

    prompt, reply = read_messages(tmp_path)
    assert prompt["content"] == "Say hi"
    # The Run ends like after any other bug in gcode
    assert reply["stop_reason"] == "crashed"
    assert reply["error_message"].endswith("KeyError: 'oops'")


def test_a_refused_run_leaves_nothing_in_the_session(
    faux: Faux, session: AgentSession, tmp_path: Path
):
    async def ask_twice() -> None:
        first = asyncio.create_task(session.prompt("Go"))
        while not session.is_running:
            await asyncio.sleep(0)
        with pytest.raises(RuntimeError):
            await session.prompt("Too early")
        await first

    faux.say("Hello")
    asyncio.run(ask_twice())

    types = [line["type"] for line in read_lines(tmp_path)]
    assert types == ["session", "run_start", "context", "message", "message", "run_end"]
