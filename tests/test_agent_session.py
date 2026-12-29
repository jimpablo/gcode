"""Listen to AgentSession like a screen does, with a made-up model."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from conftest import read_lines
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
    manager = SessionManager(tmp_path, "interactive")
    return AgentSession(faux.model, None, tmp_path, manager)


def read_only_session(settings: Path) -> list[dict[str, Any]]:
    """Read all lines of the only Session."""
    (path,) = settings.glob("sessions/*/*.jsonl")
    return read_lines(path)


def read_messages(settings: Path) -> list[dict[str, Any]]:
    """Return the messages in the only Session."""
    lines = read_only_session(settings)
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


def test_message_sent_during_a_run_joins_it(
    faux: Faux, session: AgentSession, tmp_path: Path
):
    sent: list[asyncio.Task[None]] = []
    faux.say("Hello")
    faux.say("With tabs now")

    def listen(event: AgentEvent) -> None:
        if event.type == "message_update" and not sent:
            message = session.prompt("use tabs")
            sent.append(asyncio.create_task(message, eager_start=True))

    async def carry_out() -> None:
        await session.prompt("Go")
        await sent[0]

    session.subscribe(listen)
    asyncio.run(carry_out())

    assert [line["type"] for line in read_only_session(tmp_path)] == [
        "session",
        "run_start",
        "context",
        *["message"] * 4,
        "run_end",
    ]
    asked = [m["content"] for m in read_messages(tmp_path) if m["role"] == "user"]
    assert asked == ["Go", "use tabs"]


def test_message_sent_right_after_a_run_starts_a_new_one(
    faux: Faux, session: AgentSession, tmp_path: Path
):
    sent: list[asyncio.Task[None]] = []
    faux.say("Hello")
    faux.say("Bye")

    def send() -> None:
        # The prompt() of the first Run has not returned yet
        sent.append(asyncio.create_task(session.prompt("One more"), eager_start=True))

    def listen(event: AgentEvent) -> None:
        if event.type == "agent_end" and not sent:
            # As soon as the Agent has finished what it is doing
            asyncio.get_running_loop().call_soon(send)

    async def carry_out() -> None:
        await session.prompt("Go")
        await sent[0]

    session.subscribe(listen)
    asyncio.run(carry_out())

    assert [line["type"] for line in read_only_session(tmp_path)] == [
        "session",
        "run_start",
        "context",
        *["message"] * 2,
        "run_end",
        "run_start",
        *["message"] * 2,
        "run_end",
    ]
    assert session.take_back_steering_messages() == []
