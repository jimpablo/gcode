"""Saves a conversation as a Session: a file that only ever grows.

Each line is one JSON object, and its `type` says what it holds. The first line is the
SessionHeader. Each Run then adds a RunStartEntry, a ContextEntry if it differs from the
last one, a MessageEntry for each message, and a RunEndEntry.

A line can be cut off when gcode is killed or the disk is full. It stays in the file, and
everyone who reads the file skips it.

Output of a command that is too long for the model goes into files of its own. They are in
a folder beside the Session, with the same name but without .jsonl.
"""

import json
import os
import platform
import secrets
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import IO, Any, Literal, Self

from pydantic import BaseModel, Field

from gcode.ai.types import Effort, Message, Model, StopReason, Tool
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
    # The `id` of the line before, leaving out one that was cut off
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
    # None when the user picked none. A file from an older gcode does not have it.
    effort: Effort | None = None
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


ENTRY_CLASSES: dict[str, type[SessionEntry]] = {
    "run_start": RunStartEntry,
    "context": ContextEntry,
    "message": MessageEntry,
    "run_end": RunEndEntry,
}


class SessionError(Exception):
    """The Session cannot be saved, or gcode cannot go on with it."""


@dataclass(frozen=True)
class SessionInfo:
    """What a list of Sessions shows about one of them."""

    path: Path
    # When the last line was written
    written_at: datetime
    first_message: str


class SessionManager:
    def __init__(self, cwd: Path, mode: Mode) -> None:
        self._cwd = cwd
        self._mode = mode
        # There is no file before the first Run
        self._path: Path | None = None
        # What the file holds so far
        self.messages: list[Message] = []
        # The Model of the last Run, named like `select_model` takes it
        self.last_model: str | None = None
        # The Effort of the last Run. None when it had none, or before the first Run.
        self.last_effort: Effort | None = None
        self._context: tuple[str, list[SavedTool]] | None = None
        self._last_id: str | None = None

    @classmethod
    def continue_last(cls, cwd: Path, mode: Mode) -> Self:
        """Go on with the Session of `cwd` that was written to last."""
        last = next(find_sessions(cwd), None)
        if last is None:
            raise SessionError(f"There is no conversation to go on with in {cwd}")
        return cls.open(last.path, cwd, mode)

    @classmethod
    def continue_by_id(cls, session_id: str, cwd: Path, mode: Mode) -> Self:
        """Go on with the Session of `cwd` that has exactly this ID."""
        for session in find_sessions(cwd):
            if _read_id(session.path) == session_id:
                return cls.open(session.path, cwd, mode)
        raise SessionError(
            f'There is no conversation with the ID "{session_id}" in {cwd}'
        )

    @classmethod
    def open(cls, path: Path, cwd: Path, mode: Mode) -> Self:
        """Go on with the Session in this file. It has to be one of `cwd`."""
        manager = cls(cwd, mode)
        manager._path = path
        for entry in _read_entries(path):
            manager._remember(entry)
        return manager

    @property
    def session_id(self) -> str | None:
        """What `continue_by_id` takes. None before the first message is saved: a file
        without one does not count as a Session, see `find_sessions`."""
        return _read_id(self._path) if self._path and self.messages else None

    def start_run(
        self,
        model: Model,
        effort: Effort | None,
        system_prompt: str,
        tools: Sequence[Tool],
    ) -> None:
        """Write down how the Run begins. The first Run creates the file."""
        gcode = GcodeInfo(version=version("gcode"), commit=read_gcode_commit())
        git = read_git_info(self._cwd)
        # Only now, because git takes a moment. A gcode that is stopped before this
        # leaves no file without a Run.
        if self._path is None:
            self._path = _create_file(self._cwd)
        # Make the entry after the file, or its time could be before the header's
        self._add(
            RunStartEntry(
                parent_id=self._last_id,
                mode=self._mode,
                provider=model.provider,
                model=model.id,
                max_tokens=model.max_tokens,
                effort=effort,
                gcode=gcode,
                git=git,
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
        if self._context != (system_prompt, saved_tools):
            self._add(
                ContextEntry(
                    parent_id=self._last_id,
                    system_prompt=system_prompt,
                    tools=saved_tools,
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

    def create_output_file(self) -> IO[bytes]:
        """Open a new file beside the Session. It is for output that is too long."""
        assert self._path is not None
        folder = self._path.with_suffix("")
        folder.mkdir(mode=0o700, exist_ok=True)
        # Not temporary: with delete=False the file stays. This finds a name that is not
        # taken yet, and only the user may read the file (mode 0600).
        return NamedTemporaryFile(
            prefix="output-", suffix=".log", dir=folder, delete=False
        )

    def _add(self, entry: SessionEntry) -> None:
        assert self._path is not None
        _write_line(self._path, entry)
        self._remember(entry)

    def _remember(self, entry: SessionEntry) -> None:
        self._last_id = entry.id
        match entry:
            case RunStartEntry():
                self.last_model = f"{entry.provider}/{entry.model}"
                self.last_effort = entry.effort
            case ContextEntry():
                self._context = (entry.system_prompt, entry.tools)
            case MessageEntry():
                self.messages.append(entry.message)


def find_sessions(cwd: Path) -> Iterator[SessionInfo]:
    """Find the Sessions of `cwd`, the last one written to first."""
    paths = list(_session_folder(cwd).glob("*.jsonl"))
    paths.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in paths:
        info = _read_start(path, cwd)
        if info:
            yield info


def list_sessions(cwd: Path) -> list[SessionInfo]:
    """Find all Sessions of `cwd` for a list to pick from. Without any, raise an error."""
    sessions = list(find_sessions(cwd))
    if not sessions:
        raise SessionError(f"There is no conversation to go back to in {cwd}")
    return sessions


def _read_start(path: Path, cwd: Path) -> SessionInfo | None:
    """Read a file up to its first message.

    Return None if it belongs to another folder, or has no message. When gcode is killed,
    or the disk is full, right at the start, there is a file without one.
    """
    written_at = datetime.fromtimestamp(path.stat().st_mtime)
    with path.open("rb") as file:
        try:
            header = json.loads(file.readline())
        except ValueError:
            # Cut off
            return None
        # Another folder can have the same name here, see _session_folder
        if header["cwd"] != str(cwd):
            return None
        if header["version"] > FORMAT_VERSION:
            # Its other lines can look different. SessionManager.open says no to it.
            return SessionInfo(path, written_at, "(saved by a newer gcode)")
        for line in file:
            try:
                fields = json.loads(line)
            except ValueError:
                # Cut off
                continue
            if fields.get("type") == "message":
                # SessionManager.open checks whether the message is complete
                text = str(fields.get("message", {}).get("content", ""))
                return SessionInfo(path, written_at, text)
    return None


def _read_entries(path: Path) -> list[SessionEntry]:
    """Read a whole file, and return the lines that lead to the last one.

    The way goes from the last line back to the first, by `parent_id`. So a later gcode
    can return to an earlier line and go on from there, and this one still gets it right.
    """
    lines = path.read_bytes().splitlines()
    if json.loads(lines[0])["version"] > FORMAT_VERSION:
        raise SessionError(f"A newer gcode saved the Session in {path}")

    entries: dict[str, SessionEntry] = {}
    for number, line in enumerate(lines[1:], start=2):
        try:
            fields = json.loads(line)
        except ValueError:
            # Cut off. No other line has it as its parent, so the way back is complete.
            continue
        try:
            # Of a line that only a later gcode knows, this keeps the `id`
            entry_class = ENTRY_CLASSES.get(fields.get("type"), SessionEntry)
            entry = entry_class.model_validate(fields)
        except ValueError as error:
            raise SessionError(f"Cannot read line {number} of {path}") from error
        entries[entry.id] = entry

    way_back = []
    next_id: str | None = next(reversed(entries))
    while next_id is not None:
        entry = entries[next_id]
        way_back.append(entry)
        next_id = entry.parent_id
    return way_back[::-1]


def _session_folder(cwd: Path) -> Path:
    """Name the folder for the Sessions of `cwd`, like pi: /work/shop is --work-shop--

    /work-shop gets the same one. So look at the `cwd` in a file before using it.
    """
    name = str(cwd).removeprefix("/").replace("/", "-")
    return gcode_home() / "sessions" / f"--{name}--"


def _read_id(path: Path) -> str:
    """Read the ID from the name of the file, see _create_file."""
    return path.stem.rpartition("_")[2]


def _create_file(cwd: Path) -> Path:
    """Start a new Session: <time>_<id>.jsonl"""
    now = datetime.now()
    session_id = secrets.token_hex(4)
    folder = _session_folder(cwd)
    path = folder / f"{now:%Y-%m-%dT%H-%M-%S}_{session_id}.jsonl"
    try:
        # Only the user may look inside: the file holds what the tools read
        folder.parent.mkdir(mode=0o700, exist_ok=True)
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
        with path.open("a+b") as file:
            # The last line may be cut off. Then start on a line of its own.
            if file.tell() > 0:
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    data = b"\n" + data
            file.write(data)
    except OSError as error:
        raise SessionError(f"Cannot save the Session in {path}: {error}") from error
