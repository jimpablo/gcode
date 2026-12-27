"""Measures how long a reply or a tool takes."""

import time
from datetime import datetime


class Stopwatch:
    """Starts at once, and remembers when that was."""

    def __init__(self) -> None:
        self.started_at = datetime.now().astimezone()
        # The time of day can be corrected on the way, but this clock never jumps
        self._start = time.monotonic()

    def elapsed_ms(self) -> int:
        return round((time.monotonic() - self._start) * 1000)
