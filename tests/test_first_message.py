"""Open the TUI with a first message, like gcode "...". The fake server is the model."""

from conftest import Gcode, OpenTui, asked, provider, write_skill
from fake_server import FakeServer


async def test_first_message_is_sent_at_once(open_tui: OpenTui, server: FakeServer):
    server.say("Hello.")
    server.say("Bye.")

    # As when it is pasted, codes for the terminal and blank space around it do not count
    async with open_tui("\x1b[31mSay\r\nhi\n") as tui:
        await tui.wait_for("Hello.")
        await tui.wait_for_end()
        await tui.send("Say bye")
        await tui.wait_for("Bye.")
        assert tui.talk == ["> Say", "hi", "Hello.", "> Say bye", "Bye."]

    assert asked(server) == ["Say\nhi", "Say bye"]


async def test_first_message_comes_after_the_old_ones(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    gcode.run("Say hi")
    server.say("Bye.")

    async with open_tui("Say bye", go_on=True) as tui:
        await tui.wait_for("Bye.")
        assert tui.talk == ["> Say hi", "Hello.", "> Say bye", "Bye."]

    assert asked(server) == ["Say hi", "Say bye"]


async def test_first_message_can_load_a_skill(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    write_skill(
        gcode.project / ".agents" / "skills" / "review",
        "---\nname: review\ndescription: Review code.\n---\n\nLook for bugs.\n",
    )
    server.say("No bugs.")

    async with open_tui("/skill:review only a.py") as tui:
        await tui.wait_for("No bugs.")
        assert tui.talk == ["> /skill:review only a.py", "No bugs."]

    (message,) = asked(server)
    assert "Look for bugs." in message
    assert message.endswith("only a.py")


async def test_first_message_can_open_the_list_of_models(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "first", "second")})
    server.say("Hello.")

    async with open_tui("/model") as tui:
        await tui.wait_for("Enter to pick, Esc to leave")
        await tui.press("down", "enter")
        await tui.wait_for("project   fake/second   0 tokens")
        await tui.send("Hi")
        await tui.wait_for("Hello.")

    assert asked(server) == ["Hi"]
    assert server.requests[0].body["model"] == "second"


async def test_first_message_can_be_a_mistyped_command(
    open_tui: OpenTui, server: FakeServer
):
    async with open_tui("/modle") as tui:
        await tui.wait_for("Error: Unknown command /modle.")

    assert server.requests == []


async def test_first_message_can_leave_gcode(open_tui: OpenTui, server: FakeServer):
    async with open_tui("/quit") as tui:
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")

    assert server.requests == []
