"""PROTOTYPE, throwaway. Question: how does the first TUI look and behave? (issue 33)

Three looks for one conversation. Tab goes to the next look:

  A  One line    each tool is one line, like Mistral Vibe. Ctrl+O shows the output.
  B  Boxes       each tool is a box with the end of its output, like pi.
  C  Two columns the talk on the left, the tools and their output on the right.

Shift+Tab changes what happens to a message that is sent during a Run.

`make tui` uses a scripted model and costs nothing. `make tui-real` uses the first model
in models.json. Both work in a new practice folder, with the real loop and real tools.
"""

import asyncio
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message as TextualMessage
from textual.screen import ModalScreen
from textual.widgets import Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from gcode.ai.types import (
    AssistantMessage,
    Context,
    DoneEvent,
    ErrorEvent,
    Message,
    Model,
    StartEvent,
    TextContent,
    TextDeltaEvent,
    ThinkingContent,
    ThinkingDeltaEvent,
    ToolCall,
    ToolResultMessage,
    Usage,
    UserMessage,
)
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.model_config import list_models, select_model

# ---------------------------------------------------------------- the practice folder

CALC = '''def add(a, b):
    return a - b


def multiply(a, b):
    return a * b
'''

TEST_CALC = '''import unittest

from calc import add, multiply


class TestCalc(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_multiply(self):
        self.assertEqual(multiply(2, 3), 6)


if __name__ == "__main__":
    unittest.main()
'''


def fill_practice_folder(folder: Path) -> None:
    (folder / "calc.py").write_text(CALC)
    (folder / "test_calc.py").write_text(TEST_CALC)


# ---------------------------------------------------------------- the scripted model


@dataclass
class Step:
    """One reply of the scripted model."""

    text: str = ""
    thinking: str = ""
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    error: str = ""


RUN_TESTS = {"command": "python3 -m unittest -v test_calc.py"}
SLOW = "for i in $(seq 1 12); do echo checking part $i of 12; sleep 1; done; echo ok"

SCRIPTS = [
    [
        Step(
            thinking="The user wants the test fixed. First I run it to see what fails.",
            text="I'll run the tests first.",
            tool="bash",
            args=RUN_TESTS,
        ),
        Step(tool="read", args={"path": "calc.py"}),
        Step(
            text="`add` subtracts. I'll fix that.",
            tool="edit",
            args={
                "path": "calc.py",
                "edits": [{"oldText": "return a - b", "newText": "return a + b"}],
            },
        ),
        Step(tool="bash", args=RUN_TESTS),
        Step(
            text="Fixed. Both tests pass now.\n\n"
            "**What was wrong:** `add` in `calc.py` used `-` instead of `+`.\n\n"
            "```python\ndef add(a, b):\n    return a + b\n```\n\n"
            "- `calc.py`: one line changed\n- `test_calc.py`: not touched\n"
        ),
    ],
    [
        Step(
            text="This takes about 12 seconds. Try Esc now, or send another message.",
            tool="bash",
            args={"command": SLOW},
        ),
        Step(tool="bash", args={"command": "ls -la"}),
        Step(text="All 12 parts are fine."),
    ],
    [
        Step(text="Let me look at a file that isn't there.", tool="read",
             args={"path": "missing.py"}),
        Step(error="529 overloaded_error: the scripted model pretends to be busy"),
    ],
]


class ScriptedModel:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.runs = 0
        self.steps: list[Step] = []
        self.first = True
        self.calls = 0

    def start_run(self) -> None:
        script = self.runs % len(SCRIPTS)
        if script == 0:
            fill_practice_folder(self.folder)
        self.steps = list(SCRIPTS[script])
        self.runs += 1
        self.first = True

    async def stream(self, model: Model, context: Context) -> AsyncIterator[Any]:
        reply = AssistantMessage(provider=model.provider, api=model.api, model=model.id)
        yield StartEvent(partial=reply)
        step = self.steps.pop(0) if self.steps else Step()
        last = context.messages[-1]
        text = step.text
        if isinstance(last, UserMessage) and not self.first:
            text = f"Got your message in between: “{last.content}”. {text}"
        self.first = False
        await asyncio.sleep(0.6)
        if step.thinking:
            thinking = ThinkingContent(thinking="", signature="x")
            reply.content.append(thinking)
            for word in step.thinking.split(" "):
                await asyncio.sleep(0.05)
                thinking.thinking += word + " "
                yield ThinkingDeltaEvent(delta=word + " ", partial=reply)
        if text:
            part = TextContent(text="")
            reply.content.append(part)
            for word in text.split(" "):
                await asyncio.sleep(0.04)
                part.text += word + " "
                yield TextDeltaEvent(delta=word + " ", partial=reply)
        if step.error:
            reply.stop_reason = "error"
            reply.error_message = step.error
            yield ErrorEvent(message=reply)
            return
        reply.usage = Usage(input=1200 + 300 * self.calls, output=80)
        reply.stop_reason = "stop"
        if step.tool:
            self.calls += 1
            reply.content.append(
                ToolCall(id=f"call_{self.calls}", name=step.tool, arguments=step.args)
            )
            reply.stop_reason = "toolUse"
        yield DoneEvent(message=reply)


SCRIPTED = Model(
    provider="prototype",
    id="scripted-model",
    api="anthropic-messages",
    base_url="",
    api_key="",
    max_tokens=100,
)


def old_sessions() -> list["OldSession"]:
    """Two made-up Sessions, so that /resume has something to show."""

    def reply(*content: Any) -> AssistantMessage:
        return AssistantMessage(
            content=list(content),
            provider="prototype",
            api="anthropic-messages",
            model="scripted-model",
            stop_reason="stop",
        )

    listing = ToolCall(id="old_1", name="bash", arguments={"command": "ls"})
    broken = ToolCall(id="old_2", name="read", arguments={"path": "setup.cfg"})
    return [
        OldSession(
            "today 14:20",
            [
                UserMessage(content="what is in this folder?"),
                reply(TextContent(text="Let me look."), listing),
                ToolResultMessage(
                    tool_call_id="old_1", content="calc.py\ntest_calc.py", is_error=False
                ),
                reply(TextContent(text="Two files: `calc.py` and its test.")),
                UserMessage(content="is there a config file?"),
                reply(broken),
                ToolResultMessage(
                    tool_call_id="old_2",
                    content="No such file: setup.cfg",
                    is_error=True,
                ),
                reply(TextContent(text="No, there is none.")),
            ],
        ),
        OldSession(
            "yesterday 09:03",
            [
                UserMessage(content="explain what multiply does"),
                reply(TextContent(text="It returns `a * b`.")),
            ],
        ),
    ]


@dataclass
class OldSession:
    when: str
    messages: list[Message]

    @property
    def title(self) -> str:
        for message in self.messages:
            if isinstance(message, UserMessage):
                return message.content.splitlines()[0]
        return "(empty)"


# ---------------------------------------------------------------- what is on the screen


@dataclass(eq=False)
class Item:
    """One thing in the conversation. Every look draws the same list of Items."""

    kind: str  # "user", "text", "tool", "note" or "error"
    text: str = ""
    name: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    state: str = ""  # tools: "running", "ok" or "failed"
    started: float = 0
    took: float | None = None

    @property
    def subject(self) -> str:
        """The one argument that says what the tool is about."""
        value = str(self.args.get("command") or self.args.get("path") or "")
        first, *more = value.splitlines() or [""]
        return first + (" …" if more else "")

    @property
    def seconds(self) -> str:
        if self.state == "running":
            return f"{time.monotonic() - self.started:.0f}s"
        return "" if self.took is None else f"{self.took:.1f}s"

    @property
    def details(self) -> Text:
        """All that there is to see: a diff for edit, the output for the others."""
        if self.name == "edit" and self.state != "failed":
            diff = Text()
            for change in self.args.get("edits", []):
                for line in change["oldText"].splitlines():
                    diff.append(f"- {line}\n", "red")
                for line in change["newText"].splitlines():
                    diff.append(f"+ {line}\n", "green")
            diff.rstrip()
            return diff
        return Text(self.text.strip(), "red" if self.state == "failed" else "dim")


SIGNS = {"running": ("•", "yellow"), "ok": ("✓", "green"), "failed": ("✗", "red")}


def items_from_messages(messages: list[Message]) -> list[Item]:
    """Draw a saved conversation again."""
    items: list[Item] = []
    tools: dict[str, Item] = {}
    for message in messages:
        if isinstance(message, UserMessage):
            items.append(Item("user", message.content))
        elif isinstance(message, ToolResultMessage):
            tool = tools[message.tool_call_id]
            tool.text = message.content
            tool.state = "failed" if message.is_error else "ok"
        else:
            for part in message.content:
                if isinstance(part, TextContent):
                    items.append(Item("text", part.text))
                elif isinstance(part, ToolCall):
                    tool = Item("tool", name=part.name, args=part.arguments, state="ok")
                    tools[part.id] = tool
                    items.append(tool)
    return items


class Reply(Markdown):
    """Text from the model. It can grow."""

    def __init__(self, item: Item) -> None:
        super().__init__(item.text)
        self.growing = Markdown.get_stream(self)

    async def add(self, delta: str) -> None:
        await self.growing.write(delta)


class Look(Vertical):
    """One way to show the Items."""

    title = ""

    def __init__(self) -> None:
        super().__init__(classes="look")
        self.open = False
        self.shown: dict[Item, Any] = {}

    def compose(self) -> ComposeResult:
        yield VerticalScroll(id="talk")

    def on_mount(self) -> None:
        self.query_one("#talk", VerticalScroll).anchor()

    async def add(self, item: Item) -> None:
        widget = Reply(item) if item.kind == "text" else Static(self.draw(item))
        widget.add_class(item.kind)
        self.shown[item] = widget
        await self.place(item, widget)

    async def place(self, item: Item, widget: Any) -> None:
        await self.query_one("#talk").mount(widget)

    def refresh_item(self, item: Item) -> None:
        widget = self.shown.get(item)
        if isinstance(widget, Static):
            widget.update(self.draw(item))
            widget.set_class(item.state == "failed", "failed")
            widget.set_class(item.state == "ok", "ok")

    def toggle_open(self) -> None:
        self.open = not self.open
        for item in self.shown:
            self.refresh_item(item)

    def draw(self, item: Item) -> Text:
        match item.kind:
            case "user":
                return Text.assemble(("> ", "bold orange3"), (item.text, "bold"))
            case "tool":
                return self.draw_tool(item)
            case "error":
                return Text(item.text, "red")
        return Text(item.text, "dim italic")

    def draw_tool(self, item: Item) -> Text:
        raise NotImplementedError


class OneLine(Look):
    title = "A · one line for each tool"

    def draw_tool(self, item: Item) -> Text:
        sign, color = SIGNS[item.state]
        line = Text.assemble(
            (f"{sign} ", color),
            (item.name, "bold"),
            f" {item.subject}",
            (f"  {item.seconds}", "dim"),
        )
        if self.open and item.state != "running":
            details = item.details
            line.append("\n")
            line.append_text(Text("\n").join(
                Text("  │ ", "dim") + part for part in details.split("\n")
            ))
        return line


class Boxes(Look):
    title = "B · boxes with the end of the output"

    def draw_tool(self, item: Item) -> Text:
        name = "$" if item.name == "bash" else item.name
        box = Text.assemble((f"{name} ", "bold"), (item.subject, "bold cyan"))
        lines = list(item.details.split("\n")) if item.state != "running" else []
        # Like pi: a file that was read is only named, unless it is opened
        limit = 0 if item.name == "read" and item.state == "ok" else 5
        if item.name == "edit":
            limit = 20
        hidden = 0 if self.open else max(0, len(lines) - limit)
        if hidden:
            box.append(f"\n… {hidden} more lines above, Ctrl+O to see them", "dim")
        for line in lines[hidden:]:
            box.append("\n")
            box.append_text(line)
        if item.seconds:
            word = "Running for" if item.state == "running" else "Took"
            box.append(f"\n{word} {item.seconds}", "dim italic")
        return box


class TwoColumns(Look):
    title = "C · talk on the left, tools on the right"

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield VerticalScroll(id="talk")
            with Vertical(id="side"):
                yield VerticalScroll(id="tools")
                yield VerticalScroll(Static(id="details"), id="output")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#tools", VerticalScroll).anchor()

    async def place(self, item: Item, widget: Any) -> None:
        await self.query_one("#tools" if item.kind == "tool" else "#talk").mount(widget)

    def refresh_item(self, item: Item) -> None:
        super().refresh_item(item)
        if item.kind == "tool":
            title = Text(f"{item.name} {item.subject}\n\n", "bold")
            output = Text("…") if item.state == "running" else item.details
            self.query_one("#details", Static).update(title + output)

    def draw_tool(self, item: Item) -> Text:
        sign, color = SIGNS[item.state]
        return Text.assemble(
            (f"{sign} ", color), (item.name, "bold"), f" {item.subject}",
            (f"  {item.seconds}", "dim"),
        )


LOOKS = [OneLine, Boxes, TwoColumns]

# ---------------------------------------------------------------- the app


class Input(TextArea):
    """Enter sends. Shift+Enter or Ctrl+J starts a new line."""

    class Sent(TextualMessage):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            text = self.text.strip()
            if text:
                self.clear()
                self.post_message(self.Sent(text))
        elif event.key in ("shift+enter", "ctrl+j"):
            event.stop()
            event.prevent_default()
            self.insert("\n")
        else:
            await super()._on_key(event)


class Pick(ModalScreen[int | None]):
    """Choose one line from a list."""

    BINDINGS = [Binding("escape,ctrl+c", "dismiss(None)", priority=True)]

    def __init__(self, title: str, lines: list[str]) -> None:
        super().__init__()
        self.heading, self.lines = title, lines

    def compose(self) -> ComposeResult:
        with Vertical(id="pick"):
            yield Static(Text(f"{self.heading}   (Enter to choose, Esc to go back)"))
            yield OptionList(*[Option(Text(line)) for line in self.lines])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_index)


COMMANDS = "/new  /resume  /model  /quit"


class PrototypeTui(App[None]):
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("tab", "next_look", priority=True),
        Binding("shift+tab", "next_rule", priority=True),
        Binding("ctrl+o", "toggle_open", priority=True),
        Binding("escape", "stop", priority=False),
        Binding("ctrl+c", "ctrl_c", priority=True),
        Binding("ctrl+d", "ctrl_d", priority=True),
    ]
    CSS = """
    Screen { background: #1c1c1c; }
    .look { height: 1fr; }
    #talk { height: 1fr; padding: 0 1; scrollbar-size-vertical: 1; }
    .user { margin: 1 0; border-bottom: solid #555555; }
    .text { margin: 0 0 0 2; padding: 0; background: transparent; }
    .text MarkdownFence { margin: 0 0 1 0; }
    .note, .error { margin: 0 0 1 2; }
    .tool { height: auto; }
    OneLine .tool { margin-left: 2; }
    OneLine .user { margin: 1 0 0 0; }
    OneLine .text { margin: 1 0 0 2; }
    OneLine .note, OneLine .error { margin: 1 0 0 2; }
    Boxes .tool { background: #33332a; padding: 1; margin: 0 0 1 0; }
    Boxes .tool.ok { background: #283228; }
    Boxes .tool.failed { background: #3c2828; }
    Boxes .user { background: #343541; border: none; padding: 1; }
    #side { width: 45%; border-left: solid #555555; }
    #tools { height: 40%; padding: 0 1; }
    #output { height: 60%; border-top: solid #555555; padding: 0 1; }
    #queue { height: auto; padding: 0 1; color: orange; }
    #status { height: 1; padding: 0 1; }
    Input { height: auto; max-height: 8; border: none; border-top: solid #777777;
            border-bottom: solid #777777; background: transparent; padding: 0 1; }
    Input:focus { border: none; border-top: solid #aaaaaa;
                  border-bottom: solid #aaaaaa; }
    #footer { height: 1; padding: 0 1; color: #888888; }
    #prototype { height: 1; background: #ffd75f; color: black; padding: 0 1; }
    Pick { align: center middle; }
    #pick { width: 80%; height: auto; max-height: 70%; border: round #aaaaaa;
            padding: 1; background: #262626; }
    #pick OptionList { height: auto; max-height: 15; margin-top: 1; }
    """

    def __init__(self, folder: Path, real: bool) -> None:
        super().__init__()
        self.folder = folder
        self.real = real
        self.scripted = ScriptedModel(folder)
        self.model = select_model() if real else SCRIPTED
        self.sessions = [] if real else old_sessions()
        self.items: list[Item] = []
        self.look_number = 1  # B was chosen
        self.waits_for_end = False
        self.waiting: list[str] = []
        self.running = False
        self.run_started = 0.0
        self.activity = ""
        self.tokens = Usage()
        self.quit_asked = 0.0
        self.hint = ""
        self.start_session([])

    def start_session(self, messages: list[Message]) -> None:
        self.session = AgentSession(self.model, self.folder)
        self.agent = self.session._agent
        if not self.real:
            self.agent._stream = self.scripted.stream
        self.agent.messages = list(messages)
        self.items = items_from_messages(messages)

    def compose(self) -> ComposeResult:
        yield Vertical(id="place")
        yield Static(id="queue")
        yield Static(id="status")
        yield Input(
            placeholder="Ask gcode to do something",
            highlight_cursor_line=False,
            compact=True,
        )
        yield Static(id="footer")
        yield Static(id="prototype")

    async def on_mount(self) -> None:
        await self.show_look()
        await self.say(f"gcode prototype · works in {self.folder}")
        self.query_one(Input).focus()
        self.set_interval(0.1, self.show_bars)

    # ---- drawing

    @property
    def look(self) -> Look:
        return self.query_one(Look)

    async def show_look(self) -> None:
        place = self.query_one("#place")
        is_open = bool(self.query(Look)) and self.look.open
        await place.remove_children()
        look = LOOKS[self.look_number]()
        look.open = is_open
        await place.mount(look)
        for item in list(self.items):
            await look.add(item)
            look.refresh_item(item)

    async def add(self, item: Item) -> Item:
        self.items.append(item)
        await self.look.add(item)
        return item

    async def say(self, text: str, kind: str = "note") -> None:
        await self.add(Item(kind, text))

    def show_bars(self) -> None:
        if len(self.screen_stack) > 1:
            return
        for item in self.items:
            if item.state == "running":
                self.look.refresh_item(item)
        queue = self.query_one("#queue", Static)
        when = "after this Run" if self.waits_for_end else "after this Turn"
        queue.display = bool(self.waiting)
        queue.update(Text("\n".join(f"» {text}   ({when})" for text in self.waiting)))

        status = Text()
        if self.running:
            now = time.monotonic()
            frame = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(now * 10) % 10]
            status.append(f"{frame} {self.activity}… ", "orange3")
            status.append(f"{now - self.run_started:.0f}s · Esc to stop", "dim")
        elif self.query_one(Input).text.startswith("/"):
            status.append(COMMANDS, "dim")
        elif self.hint and time.monotonic() - self.quit_asked < 2:
            status.append(self.hint, "yellow")
        self.query_one("#status", Static).update(status)

        self.query_one("#footer", Static).update(
            f"{self.folder.name} · {self.model.provider}/{self.model.id} · "
            f"↑{self.tokens.input} ↓{self.tokens.output}"
        )
        rule = "after the whole Run" if self.waits_for_end else "after this Turn"
        self.query_one("#prototype", Static).update(
            f"Tab: {LOOKS[self.look_number].title}  │  "
            f"Shift+Tab: new messages go in {rule}"
        )

    # ---- a Run

    async def on_input_sent(self, event: Input.Sent) -> None:
        text = event.text
        if text.startswith("/"):
            await self.command(text)
        elif self.running:
            self.waiting.append(text)
            if not self.waits_for_end:
                self.agent.steer(text)
        else:
            self.start_run(text)

    @work(exclusive=True)
    async def start_run(self, prompt: str) -> None:
        self.running = True
        self.run_started = time.monotonic()
        self.activity = "Waiting for the model"
        if not self.real:
            self.scripted.start_run()
        text: Item | None = None
        tools: dict[str, Item] = {}
        async for event in self.agent.prompt(prompt, self.model):
            match event.type:
                case "message_start":
                    text = None
                case "message_update":
                    part = event.assistant_message_event
                    if part.type == "thinking_delta":
                        self.activity = "Thinking"
                    elif part.type == "text_delta":
                        self.activity = "Writing"
                        if text is None:
                            text = await self.add(Item("text"))
                        text.text += part.delta
                        reply = self.look.shown.get(text)
                        if isinstance(reply, Reply):
                            await reply.add(part.delta)
                case "message_end":
                    message = event.message
                    if message.role == "user":
                        if message.content in self.waiting:
                            self.waiting.remove(message.content)
                        await self.add(Item("user", message.content))
                    elif message.role == "assistant":
                        self.tokens.input += message.usage.input
                        self.tokens.output += message.usage.output
                        if message.stop_reason == "error":
                            await self.say(f"Error: {message.error_message}", "error")
                        elif message.stop_reason == "aborted":
                            await self.say("Stopped.")
                        elif message.stop_reason == "length":
                            await self.say("The answer was cut off.", "error")
                case "tool_execution_start":
                    self.activity = f"Running {event.tool_name}"
                    item = Item(
                        "tool",
                        name=event.tool_name,
                        args=event.args,
                        state="running",
                        started=time.monotonic(),
                    )
                    tools[event.tool_call_id] = await self.add(item)
                    self.look.refresh_item(item)
                case "tool_execution_end":
                    item = tools[event.tool_call_id]
                    item.text = event.result
                    item.state = "failed" if event.is_error else "ok"
                    item.took = time.monotonic() - item.started
                    self.look.refresh_item(item)
                    self.activity = "Waiting for the model"
        self.running = False
        if self.waiting:
            # Messages that did not get into this Run start the next one
            self.agent.take_steering()
            later, self.waiting = "\n\n".join(self.waiting), []
            self.call_later(self.start_run, later)

    # ---- keys

    async def action_next_look(self) -> None:
        self.look_number = (self.look_number + 1) % len(LOOKS)
        await self.show_look()

    def action_next_rule(self) -> None:
        if not self.waiting:
            self.waits_for_end = not self.waits_for_end

    def action_toggle_open(self) -> None:
        self.look.toggle_open()

    def action_stop(self) -> None:
        if not self.running:
            return
        # Like pi: messages that still wait go back to the input
        if self.waiting:
            self.agent.take_steering()
            box = self.query_one(Input)
            box.text = "\n\n".join([*self.waiting, box.text]).strip()
            box.move_cursor(box.document.end)
            self.waiting = []
        self.agent.abort()

    def action_ctrl_c(self) -> None:
        box = self.query_one(Input)
        if selected := (self.screen.get_selected_text() or box.selected_text):
            self.copy_to_clipboard(selected)
            self.screen.clear_selection()
        elif self.running:
            self.action_stop()
        elif box.text:
            box.clear()
        elif time.monotonic() - self.quit_asked < 2:
            self.exit()
        else:
            self.quit_asked = time.monotonic()
            self.hint = "Press Ctrl+C again to quit"

    def action_ctrl_d(self) -> None:
        if not self.running and not self.query_one(Input).text:
            self.exit()

    # ---- commands

    async def command(self, text: str) -> None:
        if text == "/quit":
            self.exit()
        elif self.running:
            await self.say("Stop the Run first (Esc).")
        elif text == "/new":
            self.keep_session()
            self.start_session([])
            await self.show_look()
        elif text == "/resume":
            self.resume()
        elif text == "/model":
            self.choose_model()
        else:
            await self.say(f"There is no {text}. There are: {COMMANDS}")

    def keep_session(self) -> None:
        if self.agent.messages:
            when = f"today {datetime.now():%H:%M}"
            self.sessions.insert(0, OldSession(when, self.agent.messages))

    @work
    async def resume(self) -> None:
        if not self.sessions:
            await self.say("There is no older Session yet. /new makes one.")
            return
        lines = [f"{old.when:<17}{old.title}" for old in self.sessions]
        choice = await self.push_screen_wait(Pick("Resume a Session", lines))
        if choice is not None:
            chosen = self.sessions.pop(choice)
            self.keep_session()
            self.start_session(chosen.messages)
            await self.show_look()

    @work
    async def choose_model(self) -> None:
        names = list_models() if self.real else [
            "prototype/scripted-model", "deepseek/made-up-model", "zhipu/made-up-model"
        ]
        choice = await self.push_screen_wait(Pick("Choose a Model", names))
        if choice is not None:
            if self.real:
                self.model = select_model(names[choice])
            else:
                provider, name = names[choice].split("/")
                self.model = SCRIPTED.model_copy(
                    update={"provider": provider, "id": name}
                )
            await self.say(f"The next message goes to {names[choice]}.")


if __name__ == "__main__":
    practice = Path(tempfile.mkdtemp(prefix="gcode-practice-"))
    fill_practice_folder(practice)
    PrototypeTui(practice, real="--real" in sys.argv).run()
