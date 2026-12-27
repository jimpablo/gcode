"""Interactive Mode: hold a conversation in the terminal, with any number of Runs.

A Run and the screen work side by side. Every Agent Event goes into a queue, and the
screen takes it out and draws it. So a Run never waits for the screen.
"""

import asyncio
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.widgets import Static

from gcode.agent.types import AgentEvent
from gcode.ai.stopwatch import Stopwatch
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.interactive.clean_text import clean_text
from gcode.coding_agent.interactive.conversation import Conversation
from gcode.coding_agent.interactive.prompt_input import PromptInput
from gcode.coding_agent.session_manager import SessionError

# Ctrl+C has to come twice within this time to quit
QUIT_OFFER_MS = 2000


async def run_interactive_mode(session: AgentSession, cwd: Path) -> int:
    """Hold the conversation until the user quits. Return the exit code."""
    app = InteractiveMode(session, cwd)
    await app.run_async()
    # Textual sets it after a bug, and has printed the error by now
    return app.return_code or 0


class InteractiveMode(App[None], inherit_bindings=False):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #1c1c1c; }
    Conversation { height: 1fr; padding: 0 1; scrollbar-size-vertical: 1; }
    .user { background: #343541; text-style: bold; padding: 1; margin-bottom: 1; }
    .model { background: transparent; padding: 0 1; margin: 0; }
    .model MarkdownFence { margin: 0 0 1 0; }
    .tool, .note, .error { padding: 0 1; margin-bottom: 1; }
    .tool { color: ansi_bright_cyan; }
    .note { color: #888888; }
    .error { color: #ff6b6b; }
    #status { height: 1; padding: 0 2; color: orange; }
    PromptInput {
        height: auto;
        max-height: 10;
        padding: 0 2;
        background: transparent;
        border-top: solid #777777;
        border-bottom: solid #777777;
    }
    #footer { height: 1; padding: 0 2; color: #888888; }
    """

    def __init__(self, session: AgentSession, cwd: Path) -> None:
        super().__init__()
        self._session = session
        self._cwd = cwd
        self._events: asyncio.Queue[AgentEvent | Exception] = asyncio.Queue()
        session.subscribe(self._events.put_nowait)
        # Nobody else keeps the task, and Python may throw away one that nobody keeps
        self._run_task: asyncio.Task[None] | None = None
        self._run_time = Stopwatch()
        self._activity = "Working"
        # What has arrived so far of the text that the model is writing
        self._arrived = ""
        # Runs since the last Ctrl+C that could have quit
        self._quit_offer: Stopwatch | None = None

    def compose(self) -> ComposeResult:
        yield Conversation()
        yield Static(id="status")
        yield PromptInput(self._handle_key)
        yield Static(id="footer", markup=False)

    def on_mount(self) -> None:
        self.query_one(PromptInput).focus()
        self.set_interval(0.1, self._show_status)
        self._show_footer()
        self._draw_events()

    def _handle_key(self, key: str) -> bool:
        """Do what the key stands for. Return False when it only edits the text."""
        prompt_input = self.query_one(PromptInput)
        match key:
            case "enter":
                text = prompt_input.text.strip()
                if text and not self._session.is_running:
                    prompt_input.clear()
                    self._start_run(text)
            # Some terminals cannot tell Shift+Enter from Enter. Ctrl+J is for them.
            case "shift+enter" | "ctrl+j":
                prompt_input.replace("\n", *prompt_input.selection)
            case "escape":
                self._session.abort()
            case "ctrl+c":
                self._copy_stop_clear_or_quit(prompt_input)
            case "ctrl+d":
                if not self._session.is_running and not prompt_input.text:
                    self.exit()
            case _:
                return False
        return True

    def _copy_stop_clear_or_quit(self, prompt_input: PromptInput) -> None:
        """Do the first of these that makes sense right now."""
        selected = self.screen.get_selected_text() or prompt_input.selected_text
        if selected:
            self.copy_to_clipboard(selected)
            # So that the next Ctrl+C does something else
            self.screen.clear_selection()
            prompt_input.move_cursor(prompt_input.cursor_location)
        elif self._session.is_running:
            self._session.abort()
        elif prompt_input.text:
            prompt_input.clear()
        elif self._offers_to_quit():
            self.exit()
        else:
            self._quit_offer = Stopwatch()
            self._show_status()

    def _offers_to_quit(self) -> bool:
        offer = self._quit_offer
        return offer is not None and offer.elapsed_ms() < QUIT_OFFER_MS

    def _start_run(self, text: str) -> None:
        # The user may have scrolled up to read something
        self.query_one(Conversation).anchor()
        self._run_time = Stopwatch()
        # Begin right now, or a second Enter could come before the Run has begun
        self._run_task = asyncio.create_task(self._run(text), eager_start=True)
        self._show_status()

    async def _run(self, text: str) -> None:
        try:
            await self._session.prompt(text)
        except Exception as error:  # noqa: BLE001
            # The queue keeps it behind all that has happened before
            self._events.put_nowait(error)

    @work
    async def _draw_events(self) -> None:
        while True:
            await self._draw(await self._events.get())

    async def _draw(self, event: AgentEvent | Exception) -> None:
        conversation = self.query_one(Conversation)
        if isinstance(event, SessionError):
            # The Session could not be written, for example because the disk is full
            await conversation.add_error(str(event))
            return
        if isinstance(event, Exception):
            # A bug in gcode
            raise event
        match event.type:
            case "message_start":
                self._activity = "Working"
                self._arrived = ""
            case "message_update":
                piece = event.assistant_message_event
                if piece.type == "thinking_delta":
                    self._activity = "Thinking"
                elif piece.type == "text_delta":
                    self._activity = "Working"
                    self._arrived += piece.delta
                    # When more is waiting already, draw it all at once
                    if self._events.empty():
                        await conversation.draw_text(self._arrived)
            case "message_end":
                self._activity = "Working"
                # From here on only the message counts
                await conversation.add_message(event.message)
                self._show_footer()

    def _show_status(self) -> None:
        """Say what gcode is doing, in the line above the input."""
        text = ""
        if self._session.is_running:
            seconds = self._run_time.elapsed_ms() // 1000
            text = f"{self._activity}... {seconds}s, Esc to stop"
        elif self._offers_to_quit():
            text = "Press Ctrl+C again to quit"
        self.query_one("#status", Static).update(text)

    def _show_footer(self) -> None:
        """Show the folder, the Model, and the tokens of this Session."""
        model = self._session.model
        tokens = sum(
            message.usage.total
            for message in self._session.messages
            if message.role == "assistant"
        )
        text = f"{self._cwd.name}   {model.provider}/{model.id}   {tokens:,} tokens"
        self.query_one("#footer", Static).update(clean_text(text))
