"""Shared test tools: the two fake models, and a runner for the real gcode command."""

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_server import FakeServer
from faux import Faux

# uv installs the gcode command in the same folder as python
GCODE = Path(sys.executable).parent / "gcode"


def provider(server: FakeServer, *model_ids: str) -> dict[str, Any]:
    """A models.json entry for a Provider that lives at the fake server."""
    return {
        "baseUrl": server.url,
        "api": "anthropic-messages",
        "apiKey": "test-key",
        "models": [{"id": model_id} for model_id in model_ids],
    }


class Gcode:
    """Runs the real gcode command in its own project folder, with its own settings."""

    def __init__(self, folder: Path) -> None:
        self.settings = folder / "settings"
        self.project = folder / "project"
        self.settings.mkdir()
        self.project.mkdir()
        # A clean environment: no real keys, and no proxy on the way to the fake server
        self.env = {"GCODE_HOME": str(self.settings), "NO_PROXY": "127.0.0.1"}

    def write_models(self, providers: dict[str, Any]) -> None:
        text = json.dumps({"providers": providers})
        (self.settings / "models.json").write_text(text, encoding="utf-8")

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


@pytest.fixture
def faux() -> Iterator[Faux]:
    with Faux() as faux_model:
        yield faux_model
