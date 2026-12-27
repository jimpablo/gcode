"""Saves a conversation as a Session: a file that only ever grows.

Each line is one JSON object, and its `type` says what it holds:

    session      the first line: which folder, and the version of this format
    run_start    a Run begins: which Model, and which gcode
    context      what the model gets to see besides the messages
    message      from the user, the model or a tool
    run_end      how the Run ended. It is missing when gcode was killed.
"""

import hashlib
import json
import os
import platform
import secrets
import traceback
from collections.abc import Sequence
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

from gcode.agent.types import AgentEvent
from gcode.ai.types import Model, Tool
from gcode.coding_agent.paths import gcode_home

# Raise it only when an older gcode would read the file wrongly
FORMAT_VERSION = 1

Mode = Literal["print", "interactive"]


class SessionError(Exception):
    """The Session cannot be saved."""


class SessionFile:
    def __init__(self, cwd: Path, mode: Mode) -> None:
        self._cwd = cwd
        self._mode = mode
        # There is no file before the first Run
        self._path: Path | None = None
        self._last_id: str | None = None

    def start_run(
        self, model: Model, system_prompt: str, tools: Sequence[Tool]
    ) -> None:
        """Write down how the Run begins. The first Run creates the file."""
        if self._path is None:
            self._path = _create_file(self._cwd)
        self._add(
            "run_start",
            mode=self._mode,
            provider=model.provider,
            model=model.id,
            max_tokens=model.max_tokens,
            gcode={"version": version("gcode")},
        )
        self._add(
            "context",
            system_prompt=system_prompt,
            tools=[
                {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters.model_json_schema(),
                }
                for tool in tools
            ],
        )

    def save_event(self, event: AgentEvent) -> None:
        """Save what an Agent Event adds to the Session. Most of them add nothing."""
        if event.type == "message_end":
            self._add("message", message=event.message.model_dump())
        elif event.type == "agent_end":
            reply = event.messages[-1]
            assert reply.role == "assistant"
            self._add(
                "run_end", stop_reason=reply.stop_reason, error=reply.error_message
            )

    def save_crash(self, error: Exception) -> None:
        """End the Run after a bug in gcode. No Agent Event tells about that."""
        if isinstance(error, SessionError):
            # Not a bug, and nothing more can be saved
            return
        # The message alone, such as 'id', does not help to find a bug
        text = "".join(traceback.format_exception(error))
        self._add("run_end", stop_reason="crashed", error=text)

    def _add(self, line_type: str, **fields: Any) -> None:
        """Add a line that names the line before it."""
        assert self._path is not None
        # Long enough that no two lines of a file ever get the same one
        line_id = secrets.token_hex(8)
        line = {
            "type": line_type,
            "id": line_id,
            "parent_id": self._last_id,
            "timestamp": _format_time(datetime.now()),
            **fields,
        }
        _write_line(self._path, line)
        self._last_id = line_id


def _create_file(cwd: Path) -> Path:
    """Start a new Session: sessions/<folder name>-<hash>/<time>_<id>.jsonl"""
    now = datetime.now()
    session_id = secrets.token_hex(4)
    sessions = gcode_home() / "sessions"
    # The hash keeps folders with the same name apart
    path_hash = hashlib.sha256(bytes(cwd)).hexdigest()[:6]
    folder = sessions / f"{cwd.name}-{path_hash}"
    path = folder / f"{now:%Y-%m-%dT%H-%M-%S}_{session_id}.jsonl"
    try:
        # Only the user may look inside: the file holds what the tools read
        sessions.mkdir(mode=0o700, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        path.touch(mode=0o600, exist_ok=False)
    except OSError as error:
        raise SessionError(f"Cannot save the Session in {path}: {error}") from error

    first_line = {
        "type": "session",
        "version": FORMAT_VERSION,
        "id": session_id,
        "timestamp": _format_time(now),
        "cwd": str(cwd),
        "os": platform.platform(),
    }
    _write_line(path, first_line)
    return path


def _write_line(path: Path, line: dict[str, Any]) -> None:
    text = json.dumps(line, ensure_ascii=False) + "\n"
    # A prompt or a reply can have a piece that is not valid text, such as a stray byte
    # or half an emoji. JSON has a way to write it: \udcff
    data = text.encode(errors="backslashreplace")
    try:
        # Unlike open(path, "ab"), this does not create the file again when somebody has
        # deleted it. The new one would miss all that came before.
        with open(os.open(path, os.O_WRONLY | os.O_APPEND), "ab") as file:
            file.write(data)
    except OSError as error:
        raise SessionError(f"Cannot save the Session in {path}: {error}") from error


def _format_time(time: datetime) -> str:
    """Write a local time with its distance to UTC: 2026-12-26T14:41:29.123-08:00"""
    return time.astimezone().isoformat(timespec="milliseconds")
