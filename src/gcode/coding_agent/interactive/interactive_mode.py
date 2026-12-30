"""Interactive Mode: hold a conversation in the terminal, with any number of Runs.

A Run and the screen work side by side. Every Agent Event goes into a queue, and the
screen takes it out and draws it. So a Run never waits for the screen.
"""

import asyncio
import functools
import math
import re
import signal
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from itertools import takewhile
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.widgets import Static

from gcode.agent.types import AgentEvent, AutoRetryStartEvent
from gcode.ai.stopwatch import Stopwatch
from gcode.ai.types import EFFORTS, Effort, Message
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.interactive.clean_text import clean_line, clean_text
from gcode.coding_agent.interactive.conversation import Conversation
from gcode.coding_agent.interactive.picker import Picker
from gcode.coding_agent.interactive.prompt_input import PromptInput
from gcode.coding_agent.model_config import ConfigError, list_models, select_model
from gcode.coding_agent.session_manager import (
    SessionError,
    SessionInfo,
    SessionManager,
    list_sessions,
)
from gcode.coding_agent.skills import SKILL_PREFIX, shorten_skill_message

# Ctrl+C has to come twice within this time to quit
QUIT_OFFER_MS = 2000

WAITING = "Waiting for the model"

# A paste by the terminal, and the key that pastes what was copied in gcode
PASTE_KEYS = ("paste", "ctrl+v")

# One word that starts with "/" and has no other "/". "/Users/me" and "/skill:..." go to
# the model instead.
COMMAND = re.compile(r"/[^/\s]*")


def _is_command(text: str) -> bool:
    return COMMAND.fullmatch(text) is not None and not text.startswith(SKILL_PREFIX)


@dataclass(frozen=True)
class _Command:
    """What a command such as /new says about itself in the list, and what it does."""

    description: str
    run: Callable[[], None]


@dataclass(frozen=True)
class _OpenedSession:
    """What to draw when a Session opens: its old messages, and any warnings below."""

    messages: list[Message]
    warnings: list[str]


async def run_interactive_mode(
    session: AgentSession,
    cwd: Path,
    prompt: str | None,
    *,
    keeps_model: bool,
    keeps_effort: bool,
) -> int:
    """Hold the conversation until the user quits. Return the exit code."""
    app = InteractiveMode(
        session, cwd, prompt, keeps_model=keeps_model, keeps_effort=keeps_effort
    )
    # Another program that wants gcode to end, and a closed terminal window. Ctrl+C is a
    # key here, so SIGINT too can only come from another program.
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        # Programs usually return this number after a signal
        leave = functools.partial(app.leave, return_code=128 + number)
        asyncio.get_running_loop().add_signal_handler(number, leave)
    await app.run_async()
    # After a bug, Textual has set it to 1 and printed the error
    return_code = app.return_code or 0
    # Only for a user who has left. After a signal, maybe nobody is there to read it.
    if return_code == 0 and app.session_id:
        # The command has a line of its own, so that it is easy to copy
        print(f"\nTo resume this session:\ngcode --resume {app.session_id}")
    return return_code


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
    .note, .warning, .error { padding: 0 1; margin-bottom: 1; }
    .note { color: #888888; }
    .warning { color: orange; }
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
    Picker {
        max-height: 10;
        padding: 0 2;
        background: transparent;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    Picker > .option-list--option-highlighted {
        background: #343541;
        color: white;
        text-style: bold;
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

    def __init__(
        self,
        session: AgentSession,
        cwd: Path,
        prompt: str | None,
        *,
        keeps_model: bool,
        keeps_effort: bool,
    ) -> None:
        """`prompt` is the first message, from the command line. With `keeps_model`, the
        user has also picked the Model there, and the list of gcode -r keeps it. The
        same goes for `keeps_effort`."""
        super().__init__()
        self._cwd = cwd
        self._first_prompt = prompt
        self._keeps_model = keeps_model
        self._keeps_effort = keeps_effort
        # What the screen still has to draw. A text is an error to show to the user, and
        # _OpenedSession takes the place of the conversation on the screen. None is
        # nothing to draw: it only wakes up the drawing when gcode leaves.
        self._events: asyncio.Queue[
            AgentEvent | _OpenedSession | Exception | str | None
        ]
        self._events = asyncio.Queue()
        # Set when gcode is about to leave
        self._exit_code: int | None = None
        self._open_session(session)
        self._commands = {
            "/new": _Command("Start an empty conversation", self._start_new_session),
            "/resume": _Command(
                "Go on with an old conversation", self._open_session_list
            ),
            "/model": _Command("Pick another model", self._open_model_list),
            "/effort": _Command(
                "Say how hard the model should think", self._open_effort_list
            ),
            "/quit": _Command("Leave gcode", self.leave),
        }
        # One for each message that was sent. When it starts a Run, the task ends with the
        # Run. When it joins one, the task ends at once.
        # Nobody else keeps them, and Python may throw away a task that nobody keeps.
        self._prompt_tasks: set[asyncio.Task[None]] = set()
        # What gcode is doing, and since when. AutoRetryStartEvent is the wait for a Retry.
        self._activity: str | AutoRetryStartEvent = WAITING
        self._activity_time = Stopwatch()
        # What has arrived so far of the text that the model is writing
        self._arrived = ""
        # Started by a Ctrl+C that had nothing else to do. The next one then quits.
        self._quit_offer: Stopwatch | None = None

    @property
    def session_id(self) -> str | None:
        """The ID of the Session that is open. None before its first Run."""
        return self._session.session_id

    def compose(self) -> ComposeResult:
        yield Conversation(self._session.tools)
        yield Static(id="status", markup=False)
        yield Static(id="steering-messages", markup=False)
        yield Picker()
        yield PromptInput(self._handle_key)
        yield Static(id="footer", markup=False)

    def on_mount(self) -> None:
        prompt_input = self.query_one(PromptInput)
        prompt_input.focus()
        self.set_interval(0.1, self._show_status)
        self._show_steering_messages()
        self._show_footer()
        self._draw_events()
        if self._first_prompt is not None:
            # Do what happens when the user pastes it and presses Enter
            prompt_input.insert(clean_text(self._first_prompt))
            self._handle_key("enter")
        # From now on, /resume goes on with the Model and the Effort of the picked Session
        self._keeps_model = self._keeps_effort = False

    def leave(self, return_code: int = 0) -> None:
        """Leave as soon as the screen has drawn the event that it is drawing now."""
        self._exit_code = return_code
        self._events.put_nowait(None)

    async def on_unmount(self) -> None:
        """Stop the Run. Textual calls this however gcode ends, also after a bug."""
        self._session.abort()
        await asyncio.gather(*self._prompt_tasks)

    def _handle_key(self, key: str) -> bool:
        """Do what the key stands for. Return False when it is one for the input."""
        prompt_input = self.query_one(PromptInput)
        picker = self.query_one(Picker)
        match key:
            case "up" if picker.is_open:
                picker.action_cursor_up()
            case "down" if picker.is_open:
                picker.action_cursor_down()
            case "enter" if picker.is_open:
                picker.action_select()
            case "tab" if picker.is_open:
                picker.action_tab()
            case "escape" if picker.is_open:
                picker.close()
            case "enter":
                if text := prompt_input.text.strip():
                    self._submit(text)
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
                # The user goes on typing, so the next Enter is for the input
                picker.close()
                if key not in PASTE_KEYS:
                    # This waits until the input has the letter, but not for the next key
                    prompt_input.call_next(self._list_commands, prompt_input.text)
                return False
        return True

    def _list_commands(self, text_before: str) -> None:
        """List the commands and Skills, when the user is typing the name of one."""
        typed = self.query_one(PromptInput).text
        # Not for a key that only moves the cursor
        if typed == text_before or not typed.startswith("/"):
            return
        descriptions = {
            name: command.description for name, command in self._commands.items()
        }
        for skill in self._session.skills:
            # It may have several lines
            descriptions[SKILL_PREFIX + skill.name] = clean_line(skill.description)
        # A Skill is also found without "skill:"
        short = {name: name.replace(SKILL_PREFIX, "/") for name in descriptions}
        names = [
            name
            for name in descriptions
            if name.startswith(typed) or short[name].startswith(typed)
        ]
        if not names:
            return
        # Whoever types a whole name wants this one, and not a longer one
        names.sort(key=lambda name: typed not in (name, short[name]))
        width = max(map(len, names))
        self.query_one(Picker).open(
            [f"{name:<{width}}   {descriptions[name]}" for name in names],
            0,
            lambda index: self._submit(names[index]),
            on_tab=lambda index: self._write(f"{names[index]} "),
        )

    def _write(self, text: str) -> None:
        """Put a text into the input, in place of what is there."""
        prompt_input = self.query_one(PromptInput)
        prompt_input.clear()
        prompt_input.insert(clean_text(text))

    def _copy_stop_clear_or_quit(self, prompt_input: PromptInput) -> None:
        """Do the first of these that makes sense right now."""
        # Every Ctrl+C uses up the offer, so only two in a row can quit
        quits = self._offers_to_quit()
        self._quit_offer = None
        picker = self.query_one(Picker)
        selected = self.screen.get_selected_text() or prompt_input.selected_text
        if selected:
            self.copy_to_clipboard(selected)
            # So that the next Ctrl+C does something else
            self.screen.clear_selection()
            prompt_input.move_cursor(prompt_input.cursor_location)
        elif picker.is_open:
            picker.close()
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

    def _submit(self, text: str) -> None:
        """Take a text out of the input, and do what it says."""
        self.query_one(PromptInput).clear()
        if _is_command(text):
            self._carry_out(text)
        else:
            self._send(text)

    def _carry_out(self, command: str) -> None:
        if command not in self._commands:
            names = ", ".join([*self._commands, f"{SKILL_PREFIX}name"])
            self._show_error(f"Unknown command {command}. Commands: {names}")
        elif self._session.is_running and command != "/quit":
            self._show_error(f"Stop gcode with Esc first, then type {command} again")
        else:
            self._commands[command].run()

    def _show_error(self, text: str) -> None:
        # The user may have scrolled up, and would not see it
        self.query_one(Conversation).anchor()
        self._events.put_nowait(text)

    def _start_new_session(self) -> None:
        self._change_session(SessionManager(self._cwd, "interactive"))

    def _change_session(self, manager: SessionManager) -> None:
        """Leave this conversation for the one in `manager`. Keep Model and Effort."""
        # Only the old AgentSession has them, and the screen may be behind
        self._take_back_steering_messages()
        old = self._session
        self._open_session(AgentSession(old.model, old.effort, self._cwd, manager))

    def _open_session(self, session: AgentSession) -> None:
        """Go on with this AgentSession, and draw what it holds so far."""
        self._session = session
        session.subscribe(self._events.put_nowait)
        # The queue may still hold the end of the conversation before. This comes after
        # it. A copy, or the messages of the next Run could be drawn twice.
        self._events.put_nowait(
            _OpenedSession(list(session.messages), list(session.warnings))
        )

    def _open_session_list(self) -> None:
        try:
            sessions = list_sessions(self._cwd)
        except (SessionError, OSError) as error:
            self._show_error(str(error))
            return
        choices = [_describe(session) for session in sessions]
        # Not the ones at the time of the pick: the list stays open after the start
        keeps_model, keeps_effort = self._keeps_model, self._keeps_effort
        self.query_one(Picker).open(
            choices,
            0,
            lambda index: self._resume(sessions[index].path, keeps_model, keeps_effort),
        )

    def _resume(self, path: Path, keeps_model: bool, keeps_effort: bool) -> None:
        try:
            manager = SessionManager.open(path, self._cwd, "interactive")
        except (SessionError, OSError) as error:
            self._show_error(str(error))
            return
        self._change_session(manager)
        if not keeps_effort:
            self._session.effort = manager.last_effort
        if keeps_model:
            return
        try:
            self._session.model = select_model(manager.last_model)
        except ConfigError as error:
            name = self._session.model.name
            self._show_error(f"{error}. gcode goes on with {name}.")

    def _open_model_list(self) -> None:
        try:
            names = list_models()
        except ConfigError as error:
            self._show_error(str(error))
            return
        name = self._session.model.name
        # models.json may have changed since gcode started
        current = names.index(name) if name in names else 0
        self.query_one(Picker).open(
            names, current, lambda index: self._change_model(names[index])
        )

    def _change_model(self, name: str) -> None:
        try:
            self._session.model = select_model(name)
        except ConfigError as error:
            self._show_error(str(error))
        self._show_footer()

    def _open_effort_list(self) -> None:
        choices = (None, *EFFORTS)
        self.query_one(Picker).open(
            [effort or "default" for effort in choices],
            choices.index(self._session.effort),
            lambda index: self._change_effort(choices[index]),
        )

    def _change_effort(self, effort: Effort | None) -> None:
        self._session.effort = effort
        self._show_footer()

    def _send(self, text: str) -> None:
        joins_a_run = self._session.is_running
        # Begin right now, or a second Enter could come before the Run has begun
        task = asyncio.create_task(self._prompt(text), eager_start=True)
        self._prompt_tasks.add(task)
        task.add_done_callback(self._prompt_tasks.discard)
        if joins_a_run:
            self._show_steering_messages()
            return
        # The user may have scrolled up to read something
        self.query_one(Conversation).anchor()
        self._activity = WAITING
        self._activity_time = Stopwatch()
        self._show_status()

    async def _prompt(self, text: str) -> None:
        try:
            await self._session.prompt(text)
        except Exception as error:  # noqa: BLE001
            # The queue keeps it behind all that has happened before
            self._events.put_nowait(error)

    @work
    async def _draw_events(self) -> None:
        while True:
            event = await self._events.get()
            if self._exit_code is not None:
                break
            if event is not None:
                await self._draw(event)
        # Only between two events. Textual cannot close when a widget that it removes is
        # cancelled, and from exit() on, it takes a new widget for a bug.
        self.exit(return_code=self._exit_code)

    async def _draw(self, event: AgentEvent | _OpenedSession | Exception | str) -> None:
        conversation = self.query_one(Conversation)
        if isinstance(event, _OpenedSession):
            # A long one takes seconds, and the user may leave before its end
            messages = takewhile(lambda _: self._exit_code is None, event.messages)
            await conversation.show(messages, event.warnings)
            self._show_footer()
            return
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
                # A list of commands is only for a single word
                self.query_one(Picker).close()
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
        elif self.query_one(Picker).is_open:
            text = "Up and Down to choose, Enter to pick, Esc to leave"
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
        """Show the folder, the Model, any Effort, and the tokens of this Session."""
        tokens = sum(
            message.usage.total
            for message in self._session.messages
            if message.role == "assistant"
        )
        parts = [self._cwd.name, self._session.model.name]
        if self._session.effort:
            parts.append(self._session.effort)
        parts.append(f"{tokens:,} tokens")
        self.query_one("#footer", Static).update(clean_text("   ".join(parts)))


def _describe(session: SessionInfo) -> str:
    """Show an old Session on one line: when, and what it is about."""
    time = session.written_at
    day = "today" if time.date() == date.today() else f"{time:%Y-%m-%d}"
    when = f"{day} {time:%H:%M}"
    first = shorten_skill_message(session.first_message)
    # As wide as the longest one, 2026-12-26 18:03
    return f"{when:<16}   {clean_line(first)}"
