"""Runs the real gcode in a pseudo-terminal, like a terminal window does."""

import fcntl
import os
import pty
import re
import select
import struct
import subprocess
import termios
import time
from collections.abc import Callable
from pathlib import Path

from conftest import GCODE, Gcode

# The codes that Textual puts between the words
CODES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b.")

# gcode has left the full screen, and the terminal is as before
LEFT_FULL_SCREEN = "\x1b[?1049l"


class Terminal:
    def __init__(
        self, gcode: Gcode, *args: str, program: str = str(GCODE), without: str = ""
    ) -> None:
        """`without` names a stream that is not connected to the terminal."""
        # The test holds one end. gcode gets the other one, and takes it for a terminal.
        self._our_end, its_end = pty.openpty()
        rows, columns = 40, 100
        size = struct.pack("HHHH", rows, columns, 0, 0)
        fcntl.ioctl(its_end, termios.TIOCSWINSZ, size)
        # The first program of a new session gets the first terminal that it opens as its
        # own. Only then does the system tell it when the window is closed.
        take_it = f': <>"{os.ttyname(its_end)}"; exec "$@"'
        self.process = subprocess.Popen(
            ["sh", "-c", take_it, "sh", program, *args],
            cwd=gcode.cwd,
            env=gcode.env | {"TERM": "xterm-256color"},
            stdin=subprocess.DEVNULL if without == "stdin" else its_end,
            stdout=subprocess.DEVNULL if without == "stdout" else its_end,
            stderr=subprocess.DEVNULL if without == "stderr" else its_end,
            start_new_session=True,
            text=True,
        )
        gcode.processes.append(self.process)
        os.close(its_end)
        self._received = b""

    @property
    def output(self) -> str:
        """All that gcode has written so far, with its codes."""
        return self._received.decode(errors="replace")

    @property
    def output_after_screen(self) -> str:
        """What gcode has written since it left the full screen, without the codes."""
        _, after = self.output.split(LEFT_FULL_SCREEN)
        return CODES.sub("", after)

    def press(self, keys: str) -> None:
        """Send keys as a terminal does: Enter is \\r, and Ctrl+D is \\x04."""
        os.write(self._our_end, keys.encode())

    def wait_for(self, text: str) -> None:
        """Wait until gcode has written the text."""
        self._wait_until(lambda: text in CODES.sub("", self.output), repr(text))

    def wait_for_file(self, path: Path) -> None:
        """Wait until something is written in the file."""
        self._wait_until(
            lambda: path.exists() and path.read_text(encoding="utf-8"), str(path)
        )

    def _wait_until(self, condition: Callable[[], object], what: str) -> None:
        """Wait, and read all the time, like a real terminal does.

        When nobody reads, gcode gets stuck, and then even closing the window does not
        end it.
        """
        deadline = time.monotonic() + 20
        while not condition():
            assert time.monotonic() < deadline, f"No {what}: {self.output!r}"
            assert self._read(), f"gcode ended without {what}: {self.output!r}"

    def close(self) -> None:
        """Close the window. gcode then gets SIGHUP, and nobody reads what it writes."""
        os.close(self._our_end)

    def wait_for_exit(self) -> int:
        """Wait until gcode has ended, and return its exit code."""
        # It cannot end before somebody has read all that it writes
        while self._read():
            pass
        return self.process.wait(timeout=20)

    def _read(self) -> bool:
        """Read what is there. Return False when there will never be more."""
        if not select.select([self._our_end], [], [], 0.1)[0]:
            return self.process.poll() is None
        try:
            data = os.read(self._our_end, 64 * 1024)
        except OSError:
            # Linux says it this way
            return False
        self._received += data
        return data != b""
