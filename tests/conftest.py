"""Shared test tools: the two fake models, and a runner for the real gcode command."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Any, Protocol

import pytest
from fake_server import FakeServer
from faux import Faux
from textual.widgets import Markdown
from tui import Tui, run_tui

from gcode.ai.types import Effort, Message
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.interactive.conversation import Conversation
from gcode.coding_agent.interactive.interactive_mode import InteractiveMode
from gcode.coding_agent.model_config import select_model
from gcode.coding_agent.session_manager import SessionManager

# uv installs the gcode command in the same folder as python
GCODE = Path(sys.executable).parent / "gcode"

# Runs until a test writes the file "go" in the project folder
WAIT_FOR_GO = "echo started; while [ ! -e go ]; do sleep 0.01; done; echo finished"


class OpenTui(Protocol):
    def __call__(
        self,
        prompt: str | None = None,
        *,
        go_on: bool = False,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> AbstractAsyncContextManager[Tui]:
        """Open the TUI like gcode "prompt". With `go_on`, do it like gcode -c, and with
        `model` like gcode --model."""
        ...


# A shell turns Ctrl+C off for a job in the background, and gcode would inherit that
# from the tests. So turn it on again.
signal.signal(signal.SIGINT, signal.default_int_handler)


def provider(server: FakeServer, *model_ids: str) -> dict[str, Any]:
    """A models.json entry for a Provider that lives at the fake server."""
    return {
        "baseUrl": server.url,
        "api": "anthropic-messages",
        "apiKey": "test-key",
        "models": [{"id": model_id} for model_id in model_ids],
    }


class Gcode:
    """Runs the real gcode command in its own project folder, home and settings."""

    def __init__(self, folder: Path) -> None:
        self.processes: list[subprocess.Popen[str]] = []
        self.settings = folder / "settings"
        self.home = folder / "home"
        self.project = folder / "project"
        self.settings.mkdir()
        self.home.mkdir()
        self.project.mkdir()
        # Where gcode starts. A test can pick a subfolder.
        self.cwd = self.project
        # A clean environment: no real keys, no personal files, and no proxy on the way
        # to the fake server
        self.env = {
            "GCODE_HOME": str(self.settings),
            "HOME": str(self.home),
            "NO_PROXY": "127.0.0.1",
        }

    def write_models(self, providers: dict[str, Any]) -> None:
        text = json.dumps({"providers": providers})
        (self.settings / "models.json").write_text(text, encoding="utf-8")

    def start(
        self, *args: str, stdin: int | IO[bytes] = subprocess.DEVNULL
    ) -> subprocess.Popen[str]:
        # Never the stdin of the tests: gcode could wait forever for its end
        process = subprocess.Popen(
            [GCODE, *args],
            cwd=self.cwd,
            env=self.env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.processes.append(process)
        return process

    def run(self, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess[str]:
        """Run gcode to its end. It reads `stdin` from a file, like gcode < file."""
        with TemporaryFile() as file:
            file.write(stdin)
            file.seek(0)
            process = self.start(*args, stdin=file)
        stdout, stderr = process.communicate(timeout=30)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def session_path(gcode: Gcode) -> Path:
    """Find the file of the only Session."""
    (path,) = (gcode.settings / "sessions").glob("*/*.jsonl")
    return path


def read_session(gcode: Gcode) -> list[dict[str, Any]]:
    """Read all lines of the only Session."""
    return read_lines(session_path(gcode))


def read_lines(path: Path) -> list[dict[str, Any]]:
    """Read all lines of a Session."""
    # Not splitlines(): that also splits at characters that can be inside a message
    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines.pop() == "", "The last line is not complete"
    return [json.loads(line) for line in lines]


def write_lines(path: Path, lines: list[dict[str, Any]]) -> None:
    """Replace a Session with these lines."""
    text = "".join(json.dumps(line) + "\n" for line in lines)
    path.write_text(text, encoding="utf-8")


def save_session(
    gcode: Gcode, server: FakeServer, prompt: str, reply: str = "Hello.", *options: str
) -> Path:
    """Do one Run in Print Mode, and return the file of its new Session."""
    before = set(gcode.settings.glob("sessions/*/*.jsonl"))
    server.say(reply)
    assert gcode.run(*options, prompt).returncode == 0
    (path,) = set(gcode.settings.glob("sessions/*/*.jsonl")) - before
    return path


def assert_refused(result: subprocess.CompletedProcess[str], reason: str) -> None:
    """Check for a short error. The fake server checks that the model is not asked."""
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert reason in result.stderr
    assert result.stderr.count("\n") == 1


def write_skill(folder: Path, text: str) -> Path:
    """Create a Skill folder with this SKILL.md, and return the file's path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(text, encoding="utf-8")
    return path


def system_prompt(gcode: Gcode, server: FakeServer) -> str:
    """Run gcode, and return the system prompt that the model got."""
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    result = gcode.run("Say hi")
    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr == ""
    return server.requests[-1].body["system"]


def asked(server: FakeServer) -> list[str]:
    """Return what the user has said, as the model got it in the last request."""
    messages = server.requests[-1].body["messages"]
    texts = [message["content"] for message in messages if message["role"] == "user"]
    # A list holds Tool Results
    return [text for text in texts if isinstance(text, str)]


def use_tool(
    gcode: Gcode, server: FakeServer, name: str, *calls: dict[str, Any]
) -> list[dict[str, Any]]:
    """Let the model use a tool with these arguments, and return what it gets back."""
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(*[(name, arguments) for arguments in calls])
    server.say("Done")
    result = gcode.run("Go")
    assert result.returncode == 0
    return server.requests[1].body["messages"][-1]["content"]


def wait_for_text(path: Path) -> None:
    """Wait until something is written in the file."""
    deadline = time.monotonic() + 20
    while not path.exists() or not path.read_text(encoding="utf-8"):
        assert time.monotonic() < deadline, f"Nothing was written in {path}"
        time.sleep(0.01)


def kill_while_a_command_runs(gcode: Gcode, server: FakeServer) -> Path:
    """Kill gcode in the second of three Tool Calls. Return the file that it writes."""
    started = gcode.project / "started"
    server.call_tools(
        ("bash", {"command": "echo one"}),
        # A kill leaves the command alone. With `exec` it has only this one process.
        ("bash", {"command": "echo $$ >> started; exec sleep 60"}),
        ("write", {"path": "three.txt", "content": "Hi"}),
    )
    process = gcode.start("Do three things")
    wait_for_text(started)
    process.kill()
    process.communicate(timeout=20)
    os.kill(int(started.read_text(encoding="utf-8")), signal.SIGKILL)
    return started


@pytest.fixture(autouse=True)
def isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give every test a home folder of its own, so real files in ~ never leak in."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeServer]:
    # No proxy on the way to the fake server, for tests that do not start gcode
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with FakeServer() as fake_server:
        yield fake_server


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Skip every wait of a second or more, and return how long they would have been."""
    seconds: list[float] = []
    real_sleep = asyncio.sleep

    async def sleep(delay: float) -> None:
        if delay >= 1:
            seconds.append(delay)
            delay = 0
        await real_sleep(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return seconds


@pytest.fixture
def draw_replies(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Make the screen slow: it draws no complete reply before this is set."""
    go_on = asyncio.Event()
    add_message = Conversation.add_message

    async def add_slowly(self: Conversation, message: Message) -> None:
        if message.role == "assistant":
            await go_on.wait()
        await add_message(self, message)

    monkeypatch.setattr(Conversation, "add_message", add_slowly)
    return go_on


@pytest.fixture
def removes_text(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Make the screen slow when it removes a text of the model, such as the preview of
    a reply. This is set when it begins to."""
    begins = asyncio.Event()

    async def end_slowly(self: Markdown) -> None:
        begins.set()
        await asyncio.sleep(0.05)

    monkeypatch.setattr(Markdown, "on_unmount", end_slowly, raising=False)
    return begins


@pytest.fixture
def gcode(tmp_path: Path) -> Iterator[Gcode]:
    gcode = Gcode(tmp_path)
    yield gcode
    # A failed test may leave a gcode that never ends
    for process in gcode.processes:
        process.kill()


@pytest.fixture
def faux() -> Iterator[Faux]:
    with Faux() as faux_model:
        yield faux_model


@pytest.fixture
def open_tui(
    gcode: Gcode, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> OpenTui:
    """Open the TUI in the project folder, with the fake server as the model."""
    for name, value in gcode.env.items():
        monkeypatch.setenv(name, value)
    gcode.write_models({"fake": provider(server, "model")})

    def open_it(
        prompt: str | None = None,
        *,
        go_on: bool = False,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> AbstractAsyncContextManager[Tui]:
        start = SessionManager.continue_last if go_on else SessionManager
        manager = start(gcode.project, "interactive")
        session = AgentSession(
            select_model(model or manager.last_model),
            effort or manager.last_effort,
            gcode.project,
            manager,
        )
        return run_tui(
            InteractiveMode(
                session,
                gcode.project,
                prompt,
                keeps_model=model is not None,
                keeps_effort=effort is not None,
            )
        )

    return open_it
