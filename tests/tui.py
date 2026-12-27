"""Runs the whole TUI without a terminal. A test presses keys and reads the screen.

Everything below the screen is real: AgentSession, the tools, the Session file, and the
requests, which go to the fake server.
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable

from textual import events
from textual.pilot import Pilot

from gcode.coding_agent.interactive.interactive_mode import InteractiveMode


class Tui:
    def __init__(self, app: InteractiveMode, pilot: Pilot[None]) -> None:
        self._app = app
        self._pilot = pilot

    @property
    def lines(self) -> list[str]:
        """What is on the screen right now."""
        # Textual has no public way to read it as text
        strips = self._app.screen._compositor.render_strips()
        return [strip.text.rstrip() for strip in strips]

    @property
    def screen(self) -> str:
        return "\n".join(self.lines)

    @property
    def is_open(self) -> bool:
        return self._app.is_running

    @property
    def clipboard(self) -> str:
        """What gcode has copied last."""
        return self._app.clipboard

    async def select(self, text: str) -> None:
        """Select a text on the screen with the mouse."""
        (row,) = [row for row, line in enumerate(self.lines) if text in line]
        column = self.lines[row].index(text)
        await self._pilot.mouse_down(offset=(column, row))
        await self._pilot.hover(offset=(column + len(text) - 1, row))
        await self._pilot.mouse_up(offset=(column + len(text) - 1, row))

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

    async def wait_until(self, condition: Callable[[], object], what: str) -> None:
        """Wait until the condition is true. `what` says what is missing."""
        try:
            async with asyncio.timeout(10):
                while not condition():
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
            lambda: "Esc to stop" not in self.screen, "A Run is still going on"
        )


@contextlib.asynccontextmanager
async def run_tui(app: InteractiveMode) -> AsyncGenerator[Tui]:
    # Wide enough that no line of a test has to wrap
    async with app.run_test(size=(100, 40)) as pilot:
        try:
            yield Tui(app, pilot)
        finally:
            # Leave like a user does. run_test() alone would remove the widgets while
            # gcode still draws in them.
            app.exit()
            while app.is_running:
                await asyncio.sleep(0.001)
