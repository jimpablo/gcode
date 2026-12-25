"""Shared test tools: the fake server and a runner for the real gcode command."""

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_server import FakeServer

# uv installs the gcode command in the same folder as python
GCODE = Path(sys.executable).parent / "gcode"


class Gcode:
    """Runs the real gcode command in its own project folder, with its own settings."""

    def __init__(self, folder: Path) -> None:
        self.home = folder / "home"
        self.project = folder / "project"
        self.home.mkdir()
        self.project.mkdir()
        # A clean environment: no real keys, and no proxy on the way to the fake server
        self.env = {"GCODE_HOME": str(self.home), "NO_PROXY": "127.0.0.1"}

    def write_models(self, providers: dict[str, Any]) -> None:
        text = json.dumps({"providers": providers})
        (self.home / "models.json").write_text(text, encoding="utf-8")

    def start(self, *args: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [GCODE, *args],
            cwd=self.project,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        process = self.start(*args)
        stdout, stderr = process.communicate(timeout=30)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeServer]:
    # No proxy on the way to the fake server, for tests that do not start gcode
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with FakeServer() as fake_server:
        yield fake_server


@pytest.fixture
def gcode(tmp_path: Path) -> Gcode:
    return Gcode(tmp_path)
