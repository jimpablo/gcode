"""The conversation on the screen: what the user, the model and gcode have said."""

from markdown_it import MarkdownIt
from textual.containers import VerticalScroll
from textual.widgets import Markdown, Static

from gcode.ai.types import AssistantMessage, Message
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.model_config import CUT_OFF_HINT


def _markdown_parser() -> MarkdownIt:
    # Without this option, words such as <div> are missing on the screen
    return MarkdownIt("gfm-like", {"html": False})


class Conversation(VerticalScroll, can_focus=False):
    def __init__(self) -> None:
        super().__init__()
        # The text that is still arriving. It is only a preview.
        self._preview: Markdown | None = None

    def on_mount(self) -> None:
        # Stay at the end, unless the user scrolls up
        self.anchor()

    async def show_preview(self, text: str) -> None:
        """Draw the text of a reply that is still arriving. `text` is all of it so far."""
        text = clean_text(text)
        if self._preview is None:
            self._preview = await self._add_markdown("")
        # Drawing only the new part is much faster
        new = text.removeprefix(self._preview.source)
        if new:
            await self._preview.append(new)

    async def add_message(self, message: Message) -> None:
        """Draw a complete message. It takes the place of the preview."""
        # In a batch, so that the screen never shows both
        with self.app.batch_update():
            match message.role:
                case "user":
                    await self._add_line(f"> {message.content}", "user")
                case "assistant":
                    await self._add_reply(message)
            # Only now, or a user who has scrolled up would lose the place
            if self._preview:
                await self._preview.remove()
                self._preview = None

    async def add_error(self, text: str) -> None:
        await self._add_line(f"Error: {text}", "error")

    async def _add_reply(self, reply: AssistantMessage) -> None:
        for part in reply.content:
            if part.type == "text":
                await self._add_markdown(clean_text(part.text))
        for call in reply.tool_calls:
            await self._add_line(call.name, "tool")
        if reply.stop_reason == "aborted":
            await self._add_line("Stopped.", "note")
        elif reply.failed:
            await self.add_error(reply.error_message or "")
        elif reply.stop_reason == "length":
            await self.add_error(CUT_OFF_HINT)

    async def _add_markdown(self, text: str) -> Markdown:
        markdown = Markdown(text, classes="model", parser_factory=_markdown_parser)
        await self.mount(markdown)
        return markdown

    async def _add_line(self, text: str, kind: str) -> None:
        # Without markup=False, Textual reads words such as [bold] as formatting
        await self.mount(Static(clean_text(text), markup=False, classes=kind))
