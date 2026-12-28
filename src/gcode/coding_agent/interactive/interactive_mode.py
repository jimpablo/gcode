"""Interactive Mode: hold a conversation in the terminal, with any number of Runs.

A Run and the screen work side by side. Every Agent Event goes into a queue, and the
screen takes it out and draws it. So a Run never waits for the screen.
"""

import asyncio
import functools
import math
import re
import signal
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.widgets import Static

from gcode.agent.types import AgentEvent, AutoRetryStartEvent
from gcode.ai.stopwatch import Stopwatch
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.interactive.clean_text import clean_line, clean_text
from gcode.coding_agent.interactive.conversation import Conversation
from gcode.coding_agent.interactive.prompt_input import PromptInput
from gcode.coding_agent.session_manager import SessionError

# Ctrl+C has to come twice within this time to quit
QUIT_OFFER_MS = 2000

WAITING = "Waiting for the model"

# One word that starts with "/" and has no other "/". "/Users/me" goes to the model.
COMMAND = re.compile(r"/[^/\s]*")


async def run_interactive_mode(session: AgentSession, cwd: Path) -> int:
    """Hold the conversation until the user quits. Return the exit code."""
    app = InteractiveMode(session, cwd)
    # Another program that wants gcode to end, and a closed terminal window
    for number in (signal.SIGTERM, signal.SIGHUP):
        # Programs usually return this number after a signal
        leave = functools.partial(app.leave, return_code=128 + number)
        asyncio.get_running_loop().add_signal_handler(number, leave)
    await app.run_async()
    # After a bug, Textual has set it to 1 and printed the error
    return app.return_code or 0


class InteractiveMode(App[None], inherit_bindings=False):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #1c1c1c; }
    Conversation { height: 1fr; padding: 0 1; scrollbar-size-vertical: 1; }
    .user { background: #343541; text-style: bold; padding: 1; margin-bottom: 1; }
    .model { background: transparent; padding: 0 1; margin: 0; }
    .model MarkdownFence { margin: 0 0 1 0; }
    .tool { height: auto; background: #33332a; padding: 1; margin-bottom: 1; }
    .tool.worked { background: #283228; }
    .tool.failed { background: #3c2828; }
    .note, .error { padding: 0 1; margin-bottom: 1; }
    .note { color: #888888; }
    .error { color: #ff6b6b; }
    #status {
        height: 1;
        padding: 0 2;
        color: orange;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #steering-messages {
        height: auto;
        padding: 0 2;
        color: #888888;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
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
        # What the screen still has to draw. A text is an error to show to the user.
        self._events: asyncio.Queue[AgentEvent | Exception | str] = asyncio.Queue()
        session.subscribe(self._events.put_nowait)
        self._commands = {"/quit": self.leave}
        # Nobody else keeps the task, and Python may throw away one that nobody keeps
        self._run_task: asyncio.Task[None] | None = None
        # What gcode is doing, and since when. AutoRetryStartEvent is the wait for a Retry.
        self._activity: str | AutoRetryStartEvent = WAITING
        self._activity_time = Stopwatch()
        # What has arrived so far of the text that the model is writing
        self._arrived = ""
        # Started by a Ctrl+C that had nothing else to do. The next one then quits.
        self._quit_offer: Stopwatch | None = None

    def compose(self) -> ComposeResult:
        yield Conversation(self._session.tools)
        yield Static(id="status", markup=False)
        yield Static(id="steering-messages", markup=False)
        yield PromptInput(self._handle_key)
        yield Static(id="footer", markup=False)

    def on_mount(self) -> None:
        self.query_one(PromptInput).focus()
        self.set_interval(0.1, self._show_status)
        self._show_steering_messages()
        self._show_footer()
        self._draw_events()

    def leave(self, return_code: int = 0) -> None:
        # Drawing has to end first. From exit() on, Textual allows no new widgets, and
        # takes one for a bug.
        self.workers.cancel_all()
        self.exit(return_code=return_code)

    async def on_unmount(self) -> None:
        """Stop the Run. Textual calls this however gcode ends, also after a bug."""
        self._session.abort()
        if self._run_task:
            await self._run_task

    def _handle_key(self, key: str) -> bool:
        """Do what the key stands for. Return False when it is one for the input."""
        prompt_input = self.query_one(PromptInput)
        match key:
            case "enter":
                text = prompt_input.text.strip()
                if COMMAND.fullmatch(text):
                    prompt_input.clear()
                    self._carry_out(text)
                elif text:
                    prompt_input.clear()
                    self._send(text)
            case "escape":
                self._session.abort()
            case "ctrl+c":
                self._copy_stop_clear_or_quit(prompt_input)
            case "ctrl+d":
                if not self._session.is_running and not prompt_input.text:
                    self.leave()
            case "ctrl+o":
                self.query_one(Conversation).open_or_close_boxes()
            case _:
                return False
        return True

    def _copy_stop_clear_or_quit(self, prompt_input: PromptInput) -> None:
        """Do the first of these that makes sense right now."""
        # Every Ctrl+C uses up the offer, so only two in a row can quit
        quits = self._offers_to_quit()
        self._quit_offer = None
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
        elif quits:
            self.leave()
        else:
            self._quit_offer = Stopwatch()
            self._show_status()

    def _offers_to_quit(self) -> bool:
        offer = self._quit_offer
        return offer is not None and offer.elapsed_ms() < QUIT_OFFER_MS

    def _carry_out(self, command: str) -> None:
        if command in self._commands:
            self._commands[command]()
            return
        # The user may have scrolled up, and would not see the error
        self.query_one(Conversation).anchor()
        names = ", ".join(self._commands)
        self._events.put_nowait(f"Unknown command {command}. Commands: {names}")

    def _send(self, text: str) -> None:
        # Only the Agent knows whether there is a Run that the message can join
        if self._session.steer(text):
            self._show_steering_messages()
        else:
            self._start_run(text)

    def _start_run(self, text: str) -> None:
        # The user may have scrolled up to read something
        self.query_one(Conversation).anchor()
        self._activity = WAITING
        self._activity_time = Stopwatch()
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

    async def _draw(self, event: AgentEvent | Exception | str) -> None:
        conversation = self.query_one(Conversation)
        if isinstance(event, SessionError):
            # The Session could not be written, maybe the disk is full. The Run is over,
            # but there may be no `agent_end`.
            self._take_back_steering_messages()
        if isinstance(event, str | SessionError):
            await conversation.add_error(str(event))
            return
        if isinstance(event, Exception):
            # A bug in gcode
            raise event
        match event.type:
            case "message_start":
                self._set_activity(WAITING)
                self._arrived = ""
            case "message_update":
                piece = event.assistant_message_event
                if piece.type == "thinking_delta":
                    self._set_activity("Thinking")
                elif piece.type == "text_delta":
                    self._set_activity("Working")
                    self._arrived += piece.delta
                # When more is waiting already, draw it all at once
                if self._arrived and self._events.empty():
                    await conversation.show_preview(self._arrived)
            case "message_end":
                await conversation.add_message(event.message)
                self._show_steering_messages()
                self._show_footer()
            case "tool_execution_start":
                self._set_activity(f"Running {event.tool_name}")
                conversation.start_tool(event.tool_call_id)
            case "auto_retry_start":
                self._set_activity(event)
            case "agent_end":
                self._take_back_steering_messages()

    def _take_back_steering_messages(self) -> None:
        """Put the messages that did not go in back into the input."""
        messages = self._session.take_back_steering_messages()
        if messages:
            prompt_input = self.query_one(PromptInput)
            text = "\n\n".join(messages)
            if prompt_input.text:
                text += "\n\n"
            # This keeps the cursor where the user types
            prompt_input.insert(text, (0, 0))
        self._show_steering_messages()

    def _set_activity(self, activity: str | AutoRetryStartEvent) -> None:
        if activity != self._activity:
            self._activity = activity
            self._activity_time = Stopwatch()

    def _show_status(self) -> None:
        """Say what gcode is doing, in the line above the input."""
        text = ""
        if self._session.is_running:
            text = self._describe_activity()
        elif self._offers_to_quit():
            text = "Press Ctrl+C again to quit"
        # What the server said or the name of a tool may have several lines
        self.query_one("#status", Static).update(clean_line(text))

    def _describe_activity(self) -> str:
        activity, ms = self._activity, self._activity_time.elapsed_ms()
        if isinstance(activity, str):
            return f"{activity}... {ms // 1000}s, Esc to stop"
        seconds = math.ceil(max(0, activity.delay_ms - ms) / 1000)
        attempt = f"{activity.attempt}/{activity.max_attempts}"
        return f"Trying again ({attempt}) in {seconds}s: {activity.error_message}"

    def _show_steering_messages(self) -> None:
        """List the messages that wait for the end of a Turn, one line for each."""
        lines = [
            f'Waiting: "{clean_line(message)}"'
            for message in self._session.steering_messages
        ]
        widget = self.query_one("#steering-messages", Static)
        widget.update("\n".join(lines))
        widget.display = bool(lines)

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
