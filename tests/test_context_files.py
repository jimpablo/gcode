"""Check which Context Files the model gets. The fake server plays the model."""

from conftest import Gcode, provider
from fake_server import FakeServer


def system_prompt(gcode: Gcode, server: FakeServer) -> str:
    """Run gcode, and return the system prompt that the model got."""
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    result = gcode.run("Say hi")
    assert result.returncode == 0
    # Print Mode says nothing about the files
    assert result.stdout == "Hello\n"
    assert result.stderr == ""
    return server.requests[-1].body["system"]


def test_model_gets_the_file_of_the_current_folder(gcode: Gcode, server: FakeServer):
    file = gcode.project / "AGENTS.md"
    file.write_text("Run the tests with make check.", encoding="utf-8")

    system = system_prompt(gcode, server)

    assert system.endswith(f"""

Current folder: {gcode.project}

Project-specific instructions and guidelines:

<project_instructions path="{file}">
Run the tests with make check.
</project_instructions>""")


def test_claude_md_counts_only_without_an_agents_md(gcode: Gcode, server: FakeServer):
    claude = gcode.project / "CLAUDE.md"
    claude.write_text("Rule from CLAUDE.md", encoding="utf-8")
    assert "Rule from CLAUDE.md" in system_prompt(gcode, server)

    agents = gcode.project / "AGENTS.md"
    agents.write_text("Rule from AGENTS.md", encoding="utf-8")
    system = system_prompt(gcode, server)
    assert "Rule from AGENTS.md" in system
    assert "Rule from CLAUDE.md" not in system


def test_odd_files_do_not_stop_gcode(gcode: Gcode, server: FakeServer):
    (gcode.project / "AGENTS.md").mkdir()
    # The é is one byte here, as in some old files. That is not valid UTF-8.
    (gcode.project / "CLAUDE.md").write_bytes(b"Caf\xe9 rules")

    assert "Caf\ufffd rules" in system_prompt(gcode, server)


def test_project_files_go_from_the_root_to_the_current_folder(
    gcode: Gcode, server: FakeServer
):
    (gcode.project / ".git").mkdir()
    gcode.cwd = gcode.project / "shop" / "api"
    gcode.cwd.mkdir(parents=True)
    (gcode.project.parent / "AGENTS.md").write_text("Outside rule", encoding="utf-8")
    (gcode.project / "AGENTS.md").write_text("Project rule", encoding="utf-8")
    # Each folder picks its own file. The one in between has none.
    (gcode.cwd / "CLAUDE.md").write_text("Subfolder rule", encoding="utf-8")

    system = system_prompt(gcode, server)

    assert "Outside rule" not in system
    assert system.count("<project_instructions ") == 2
    assert system.index("Project rule") < system.index("Subfolder rule")


def test_only_the_current_folder_counts_without_git(gcode: Gcode, server: FakeServer):
    gcode.cwd = gcode.project / "practice"
    gcode.cwd.mkdir()
    (gcode.project / "AGENTS.md").write_text("Rule from above", encoding="utf-8")
    (gcode.cwd / "AGENTS.md").write_text("Practice rule", encoding="utf-8")

    system = system_prompt(gcode, server)

    assert "Practice rule" in system
    assert "Rule from above" not in system


def test_worktree_inside_the_repo_does_not_get_the_files_of_the_repo(
    gcode: Gcode, server: FakeServer
):
    (gcode.project / ".git").mkdir()
    (gcode.project / "AGENTS.md").write_text("Old rule", encoding="utf-8")
    gcode.cwd = gcode.project / "worktrees" / "fix"
    gcode.cwd.mkdir(parents=True)
    # git makes a file here, not a folder
    (gcode.cwd / ".git").write_text(
        "gitdir: ../../.git/worktrees/fix", encoding="utf-8"
    )
    (gcode.cwd / "AGENTS.md").write_text("New rule", encoding="utf-8")

    system = system_prompt(gcode, server)

    assert "New rule" in system
    assert "Old rule" not in system


def test_personal_file_comes_first(gcode: Gcode, server: FakeServer):
    personal = gcode.home / ".agents"
    personal.mkdir()
    (personal / "AGENTS.md").write_text("Personal rule", encoding="utf-8")
    (gcode.project / "AGENTS.md").write_text("Project rule", encoding="utf-8")

    system = system_prompt(gcode, server)

    assert f'<project_instructions path="{personal / "AGENTS.md"}">' in system
    assert system.index("Personal rule") < system.index("Project rule")


def test_personal_claude_md_does_not_count(gcode: Gcode, server: FakeServer):
    personal = gcode.home / ".agents"
    personal.mkdir()
    (personal / "CLAUDE.md").write_text("Not for gcode", encoding="utf-8")

    assert "Not for gcode" not in system_prompt(gcode, server)


def test_no_context_file_changes_nothing(gcode: Gcode, server: FakeServer):
    system = system_prompt(gcode, server)

    assert system.endswith(f"\n\nCurrent folder: {gcode.project}")
