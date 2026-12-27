"""Saves a conversation as a Session: a file that only ever grows.

Each line is one JSON object, and its `type` says what it holds. The first line is the
SessionHeader. Each Run then adds a RunStartEntry, a ContextEntry, a MessageEntry for
each message, and a RunEndEntry.
"""

import hashlib
import json
import platform
import secrets
from collections.abc import Sequence
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from gcode.ai.types import Message, Model, StopReason, Tool
from gcode.coding_agent.git_info import GitInfo, read_gcode_commit, read_git_info
from gcode.coding_agent.paths import gcode_home

# Raise it only when an older gcode would read the file wrongly
FORMAT_VERSION = 1

Mode = Literal["print", "interactive"]


def _format_time(time: datetime) -> str:
    """Write a local time with its distance to UTC: 2026-12-26T14:41:29.123-08:00"""
    return time.astimezone().isoformat(timespec="milliseconds")


class SessionHeader(BaseModel):
    """The first line: where the conversation takes place."""

    type: Literal["session"] = "session"
    version: int = FORMAT_VERSION
    id: str
    timestamp: str
    cwd: str
    os: str


class SessionEntry(BaseModel, frozen=True):
    """What all the other lines have in common. A line never changes."""

    type: str
    # Long enough that no two lines of a file ever get the same one
    id: str = Field(default_factory=lambda: secrets.token_hex(8))
    # The `id` of the line before
    parent_id: str | None
    timestamp: str = Field(default_factory=lambda: _format_time(datetime.now()))


class GcodeInfo(BaseModel):
    """Which gcode was running."""

    version: str
    # None when gcode does not run from its own git checkout, or without git
    commit: str | None


class RunStartEntry(SessionEntry):
    type: Literal["run_start"] = "run_start"
    mode: Mode
    provider: str
    model: str
    max_tokens: int
    gcode: GcodeInfo
    # The project that gcode works in. None outside a git project, or without git.
    git: GitInfo | None


class SavedTool(BaseModel):
    """What the model knew about a tool. `parameters` is a JSON Schema."""

    name: str
    description: str
    parameters: dict[str, Any]


class ContextEntry(SessionEntry):
    """What the model gets to see besides the messages."""

    type: Literal["context"] = "context"
    system_prompt: str
    tools: list[SavedTool]


class MessageEntry(SessionEntry):
    type: Literal["message"] = "message"
    message: Message


class RunEndEntry(SessionEntry):
    """How the Run ended. This line is missing when gcode was killed."""

    type: Literal["run_end"] = "run_end"
    # Both are the ones of the last reply
    stop_reason: StopReason | None
    error: str | None


class SessionError(Exception):
    """The Session cannot be saved."""


class SessionManager:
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
            RunStartEntry(
                parent_id=self._last_id,
                mode=self._mode,
                provider=model.provider,
                model=model.id,
                max_tokens=model.max_tokens,
                gcode=GcodeInfo(version=version("gcode"), commit=read_gcode_commit()),
                git=read_git_info(self._cwd),
            )
        )
        saved_tools = [
            SavedTool(
                name=tool.name,
                description=tool.description,
                parameters=tool.parameters.model_json_schema(),
            )
            for tool in tools
        ]
        self._add(
            ContextEntry(
                parent_id=self._last_id, system_prompt=system_prompt, tools=saved_tools
            )
        )

    def append_message(self, message: Message) -> None:
        """Write down one complete message."""
        self._add(MessageEntry(parent_id=self._last_id, message=message))

    def end_run(self, stop_reason: StopReason | None, error: str | None) -> None:
        """Write down how the Run ended."""
        self._add(
            RunEndEntry(parent_id=self._last_id, stop_reason=stop_reason, error=error)
        )

    def _add(self, entry: SessionEntry) -> None:
        assert self._path is not None
        _write_line(self._path, entry)
        self._last_id = entry.id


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

    header = SessionHeader(
        id=session_id,
        timestamp=_format_time(now),
        cwd=str(cwd),
        os=platform.platform(),
    )
    _write_line(path, header)
    return path


def _write_line(path: Path, line: SessionHeader | SessionEntry) -> None:
    fields = line.model_dump()
    # JSON has no type for a time, so `default` writes it as text
    text = json.dumps(fields, ensure_ascii=False, default=_format_time) + "\n"
    # A prompt or a reply can have a piece that is not valid text, such as a stray byte
    # or half an emoji. JSON has a way to write it: \udcff
    data = text.encode(errors="backslashreplace")
    try:
        with path.open("ab") as file:
            file.write(data)
    except OSError as error:
        raise SessionError(f"Cannot save the Session in {path}: {error}") from error
