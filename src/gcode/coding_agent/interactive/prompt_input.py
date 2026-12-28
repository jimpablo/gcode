"""The box where the user types."""

from collections.abc import Callable

from textual import events
from textual.widgets import TextArea

from gcode.coding_agent.interactive.clean_text import clean_text


class PromptInput(TextArea):
    def __init__(self, handle_key: Callable[[str], bool]) -> None:
        """`handle_key` gets every key first, and "paste" when the user pastes something.
        It returns True when it has done all that the key stands for."""
        super().__init__(
            compact=True,
            highlight_cursor_line=False,
            placeholder="Ask gcode to do something",
        )
        self._handle_key = handle_key

    # Textual calls these two first, and then the ones of TextArea with the same event

    async def on_key(self, event: events.Key) -> None:
        done = self._handle_key(event.key)
        # Some terminals cannot tell Shift+Enter from Enter. Ctrl+J is for them.
        if not done and event.key in ("shift+enter", "ctrl+j"):
            self.replace("\n", *self.selection)
            done = True
        if not done and (active := self.screen.active_bindings.get(event.key)):
            # Such as Backspace. Textual would do it later, maybe after the next letter.
            done = await self.app.run_action(active.binding.action, active.node)
        if done:
            event.prevent_default()
            event.stop()

    def on_paste(self, event: events.Paste) -> None:
        self._handle_key("paste")
        event.text = clean_text(event.text)
