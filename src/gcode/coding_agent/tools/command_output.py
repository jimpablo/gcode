"""Keeps what a command prints, and gives the model the end of it."""

from collections.abc import Callable
from io import BytesIO
from typing import IO, Self

from gcode.coding_agent.tools.limits import MAX_KB, MAX_LINES

MAX_BYTES = MAX_KB * 1024


class CommandOutput:
    """Holds the output in memory, until it is too long for the model.

    From then on it can also be too big for the memory. So all of it goes into a file
    from `create_file`, and the model hears where that is.
    """

    def __init__(self, create_file: Callable[[], IO[bytes]]) -> None:
        self._create_file = create_file
        self._memory = BytesIO()
        self._file: IO[bytes] | None = None
        self._size = 0
        self._newlines = 0
        self._last_byte = b""

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        if self._file:
            self._file.close()

    def add(self, chunk: bytes) -> None:
        self._size += len(chunk)
        # Counting them later would block the program for a while if there are many
        self._newlines += chunk.count(b"\n")
        self._last_byte = chunk[-1:]
        if self._file:
            self._file.write(chunk)
            return
        self._memory.write(chunk)
        total, size = self._count()
        if total > MAX_LINES or size > MAX_BYTES:
            self._file = self._create_file()
            self._file.write(self._memory.getvalue())

    def read_end(self) -> str:
        """Return all of the output, or its end and where to find the rest."""
        total, size = self._count()
        if self._file is None:
            return _to_text(self._memory.getvalue()[:size])

        # Start one byte early, and leave out the first piece. It is a line that is
        # cut, or the empty end of the line before. If it is all of line 1, then there
        # are too many lines, so it has to go anyway.
        start = max(0, size - MAX_BYTES - 1)
        self._file.seek(start)
        end = self._file.read(size - start)
        lines = end.split(b"\n")[1:]
        if any(lines) or len(lines) >= MAX_LINES:
            lines = lines[-MAX_LINES:]
            text = _to_text(b"\n".join(lines))
            shown = f"lines {total - len(lines) + 1}-{total} of {total}"
        else:
            # One long line fills all of it, maybe with some empty lines at the end
            text = _to_text(end[-MAX_BYTES:])
            shown = f"the last {MAX_KB}KB"
        return f"{text}\n\n[Showing {shown}. Full output: {self._file.name}]"

    def _count(self) -> tuple[int, int]:
        """Return how many lines and bytes there are.

        A newline at the very end does not count. The model does not need to see it.
        """
        if self._last_byte == b"\n":
            return self._newlines, self._size - 1
        if self._size > 0:
            return self._newlines + 1, self._size
        return 0, 0


def _to_text(output: bytes) -> str:
    # Commands can print anything. A byte that is not text becomes \ufffd.
    return output.decode(errors="replace")
