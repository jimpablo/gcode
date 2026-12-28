"""Keeps what a command prints, and gives the model the end of it."""

import shutil
from collections.abc import Callable
from tempfile import TemporaryFile
from typing import IO, Self

from gcode.coding_agent.tools.limits import MAX_KB, MAX_LINES

MAX_BYTES = MAX_KB * 1024

# Finds the note that read_end() adds when there is more. It is one line.
FULL_OUTPUT_NOTE = r"\n\n\[Showing .* Full output: .*\]"


class CommandOutput:
    """Writes the output to a file, because it can be too big for the memory.

    This file has no name, so nothing is left of it, even when gcode is killed. Only
    output that is too long for the model is copied to a file from `create_file`.
    """

    def __init__(self, create_file: Callable[[], IO[bytes]]) -> None:
        self._create_file = create_file
        self._file = TemporaryFile()  # noqa: SIM115
        self._size = 0
        self._newlines = 0
        self._last_byte = b""

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._file.close()

    def add(self, chunk: bytes) -> None:
        self._file.write(chunk)
        self._size += len(chunk)
        # Counting them later would block the program for a while if there are many
        self._newlines += chunk.count(b"\n")
        self._last_byte = chunk[-1:]

    def read_end(self) -> str:
        """Return all of the output, or its end and where to find the rest."""
        size = self._size
        total = self._newlines
        if self._last_byte == b"\n":
            # It ends the last line. The model does not need to see it.
            size -= 1
        elif size > 0:
            total += 1
        if total <= MAX_LINES and size <= MAX_BYTES:
            return _to_text(self._read(0, size))

        # Start one byte early, and leave out the first piece. It is a line that is
        # cut, or the empty end of the line before. If it is all of line 1, then there
        # are too many lines, so it has to go anyway.
        end = self._read(max(0, size - MAX_BYTES - 1), size)
        lines = end.split(b"\n")[1:]
        if any(lines) or len(lines) >= MAX_LINES:
            lines = lines[-MAX_LINES:]
            text = _to_text(b"\n".join(lines))
            shown = f"lines {total - len(lines) + 1}-{total} of {total}"
        else:
            # One long line fills all of it, maybe with some empty lines at the end
            text = _to_text(end[-MAX_BYTES:])
            shown = f"the last {MAX_KB}KB"
        with self._create_file() as full_output:
            self._file.seek(0)
            shutil.copyfileobj(self._file, full_output)
        return f"{text}\n\n[Showing {shown}. Full output: {full_output.name}]"

    def _read(self, start: int, end: int) -> bytes:
        self._file.seek(start)
        return self._file.read(end - start)


def _to_text(output: bytes) -> str:
    # Commands can print anything. A byte that is not text becomes \ufffd.
    return output.decode(errors="replace")
