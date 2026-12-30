"""Runs the whole TUI without a terminal. A test presses keys and reads the screen.

Everything below the screen is real: AgentSession, the tools, the Session file, and the
requests, which go to the fake server.
"""

import asyncio
import contextlib
import re
from collections.abc import AsyncGenerator, Callable

from rich.cells import cell_len
from textual import events
from textual.pilot import Pilot
from textual.strip import Strip

from gcode.coding_agent.interactive.interactive_mode import InteractiveMode


class Tui:
    def __init__(self, app: InteractiveMode, pilot: Pilot[None]) -> None:
        self._app = app
        self._pilot = pilot

    @property
    def lines(self) -> list[str]:
        """What is on the screen right now."""
        return [strip.text.rstrip() for strip in self._strips]

    @property
    def _strips(self) -> list[Strip]:
        # Textual has no public way to read the screen
        return self._app.screen._compositor.render_strips()

    @property
    def screen(self) -> str:
        return "\n".join(self.lines)

    @property
    def talk(self) -> list[str]:
        """The conversation from top to bottom, without empty lines."""
        # Without the scroll bar on the right
        width = self._app.size.width - 1
        talk = [line[:width].strip() for line in self.lines[: self._end_of_talk]]
        return [line for line in talk if line]

    @property
    def _end_of_talk(self) -> int:
        """The row of the line that says what gcode is doing. The input is below it."""
        return self.top_of_input - 1

    @property
    def top_of_input(self) -> int:
        """The row of the line above the input. A list is right above it."""
        return next(i for i, line in enumerate(self.lines) if line.startswith("───"))

    @property
    def picture(self) -> list[Strip]:
        """The conversation with its colors, to compare it with another one."""
        return self._strips[: self._end_of_talk]

    @property
    def is_all_text(self) -> bool:
        """False when the terminal would get something else, such as an escape code."""
        return all(char.isprintable() for char in "".join(self.lines))

    def color_behind(self, text: str) -> str:
        """Say whether the background of a text is more "red", more "green" or "gray"."""
        for strip in self._strips:
            if text in strip.text:
                start = cell_len(strip.text[: strip.text.index(text)])
                (segment, *_) = strip.crop(start, start + 1)
                assert segment.style and segment.style.bgcolor
                red, green, blue = segment.style.bgcolor.get_truecolor()
                if red == green:
                    return "gray"
                return "red" if red > max(green, blue) else "green"
        raise AssertionError(f"No {text!r} on this screen:\n{self.screen}")

    @property
    def is_open(self) -> bool:
        return self._app.is_running

    @property
    def clipboard(self) -> str:
        """What gcode has copied last."""
        return self._app.clipboard

    async def select(self, text: str, to: str = "") -> None:
        """Select a text on the screen with the mouse, or all from there `to` another."""
        column, row = self._find(text)
        await self._pilot.mouse_down(offset=(column, row))
        end = to or text
        column, row = self._find(end)
        await self._pilot.hover(offset=(column + len(end) - 1, row))
        await self._pilot.mouse_up(offset=(column + len(end) - 1, row))

    def _find(self, text: str) -> tuple[int, int]:
        """Return the column and the row of a text that is on the screen once."""
        (row,) = [row for row, line in enumerate(self.lines) if text in line]
        return self.lines[row].index(text), row

    async def scroll_up(self) -> None:
        """Turn the mouse wheel over the conversation."""
        for _ in range(3):
            await self._pilot._post_mouse_events([events.MouseScrollUp], offset=(5, 5))

    async def press(self, *keys: str) -> None:
        """Press keys, such as "a", "enter" or "ctrl+c"."""
        await self._pilot.press(*keys)

    async def type(self, text: str) -> None:
        await self.press(*text)

    async def send(self, text: str) -> None:
        """Send a message. Pasting it is much faster than typing."""
        await self.paste(text)
        await self.press("enter")

    async def paste(self, text: str) -> None:
        self._app.post_message(events.Paste(text))
        await self._pilot.pause()

    @property
    def _is_drawing(self) -> bool:
        """True while the user still sees the picture before this one."""
        app = self._app
        # Textual has no public way to ask this either
        return app.is_running and bool(app._batch_count or app.screen._layout_required)

    async def wait_until(self, condition: Callable[[], object], what: str) -> None:
        """Wait until the condition is true. `what` says what is missing.

        The test never sees a picture that is only half drawn. But gcode may have more to
        draw, so wait for a text before you check what is around it."""
        try:
            async with asyncio.timeout(10):
                while self._is_drawing or not condition():
                    # Also raises the error when the TUI has crashed
                    await self._pilot.pause(0.01)
        except TimeoutError:
            lines = "\n".join(line for line in self.lines if line)
            raise AssertionError(f"{what} on this screen:\n{lines}") from None

    async def wait_for(self, text: str) -> None:
        """Wait until the text is on the screen."""
        await self.wait_until(lambda: text in self.screen, f"No {text!r}")

    async def wait_for_end(self) -> None:
        """Wait until no Run is going on, as far as the user can see."""
        await self.wait_until(
            lambda: not re.search("Esc to stop|Trying again", self.screen),
            "A Run is still going on",
        )


@contextlib.asynccontextmanager
async def run_tui(app: InteractiveMode) -> AsyncGenerator[Tui]:
    # Big enough that few lines of a test have to wrap, and nothing scrolls away
    async with app.run_test(size=(100, 60)) as pilot:
        try:
            yield Tui(app, pilot)
        finally:
            # Leave like a user does. run_test() alone would remove the widgets while
            # gcode still draws in them.
            app.leave()
            # A test that fails may leave the drawing stuck, and its error has to show up
            async with asyncio.timeout(10):
                while app.is_running:
                    await asyncio.sleep(0.001)
