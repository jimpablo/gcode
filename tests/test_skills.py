"""Check which Skills the model gets, and what happens when one is broken."""

import pytest
from conftest import Gcode, asked, provider, read_session, system_prompt, write_skill
from fake_server import FakeServer


def test_model_gets_the_skill_of_the_current_folder(gcode: Gcode, server: FakeServer):
    (gcode.project / "AGENTS.md").write_text("Run make check.", encoding="utf-8")
    skill = write_skill(
        gcode.project / ".agents" / "skills" / "release-notes",
        """---
name: release-notes
description: Write release notes from the git log.
---

Write the release notes.
""",
    )

    system = system_prompt(gcode, server)

    assert system.endswith(f"""</project_instructions>

The following skills provide specialized instructions for specific tasks.
Use the read tool to load a skill's file when the task matches its description.
A relative path in a skill, such as scripts/run.py, starts at the folder of its SKILL.md, not at the current folder. Use absolute paths in tool calls.

<available_skills>
  <skill>
    <name>release-notes</name>
    <description>Write release notes from the git log.</description>
    <location>{skill}</location>
  </skill>
</available_skills>""")


def skill_names(system: str) -> list[str]:
    """Return the Skill names from the system prompt, in the order they appear."""
    names = []
    for line in system.splitlines():
        stripped = line.strip()
        if stripped.startswith("<name>") and stripped.endswith("</name>"):
            names.append(stripped.removeprefix("<name>").removesuffix("</name>"))
    return names


def test_finds_skills_up_to_project_root_and_in_home_in_fixed_order(
    gcode: Gcode, server: FakeServer
):
    (gcode.project / ".git").mkdir()
    gcode.cwd = gcode.project / "shop" / "api"
    gcode.cwd.mkdir(parents=True)

    # Outside the project: ignored
    write_skill(
        gcode.project.parent / ".agents" / "skills" / "outside",
        "---\ndescription: Outside the project.\n---\n",
    )
    # Project root: two folders, sorted by folder name even when `name` differs
    write_skill(
        gcode.project / ".agents" / "skills" / "b-root",
        "---\nname: alpha\ndescription: From root b.\n---\n",
    )
    write_skill(
        gcode.project / ".agents" / "skills" / "a-root",
        "---\nname: zeta\ndescription: From root a.\n---\n",
    )
    # Folder in between
    write_skill(
        gcode.project / "shop" / ".agents" / "skills" / "middle",
        "---\ndescription: >\n  From the\n  middle folder.\n---\n",
    )
    # Current folder
    write_skill(
        gcode.cwd / ".agents" / "skills" / "local",
        "---\ndescription: From cwd.\n---\n",
    )
    # Home folder
    write_skill(
        gcode.home / ".agents" / "skills" / "personal",
        "---\ndescription: Personal skill.\n---\n",
    )

    system = system_prompt(gcode, server)

    assert skill_names(system) == ["local", "middle", "zeta", "alpha", "personal"]
    assert "<description>From the middle folder.</description>" in system
    assert "outside" not in system


def test_only_the_current_folder_and_home_count_without_git(
    gcode: Gcode, server: FakeServer
):
    gcode.cwd = gcode.project / "practice"
    gcode.cwd.mkdir()
    write_skill(
        gcode.project / ".agents" / "skills" / "above",
        "---\ndescription: Above.\n---\n",
    )
    write_skill(
        gcode.cwd / ".agents" / "skills" / "here",
        "---\ndescription: Here.\n---\n",
    )
    write_skill(
        gcode.home / ".agents" / "skills" / "personal",
        "---\ndescription: Personal.\n---\n",
    )

    assert skill_names(system_prompt(gcode, server)) == ["here", "personal"]


def test_worktree_stops_at_its_own_git_file(gcode: Gcode, server: FakeServer):
    (gcode.project / ".git").mkdir()
    write_skill(
        gcode.project / ".agents" / "skills" / "repo-skill",
        "---\ndescription: From repo.\n---\n",
    )
    gcode.cwd = gcode.project / "worktrees" / "fix"
    gcode.cwd.mkdir(parents=True)
    (gcode.cwd / ".git").write_text(
        "gitdir: ../../.git/worktrees/fix", encoding="utf-8"
    )
    write_skill(
        gcode.cwd / ".agents" / "skills" / "worktree-skill",
        "---\ndescription: From worktree.\n---\n",
    )

    assert skill_names(system_prompt(gcode, server)) == ["worktree-skill"]


def test_linked_folders_are_found_and_non_skills_are_ignored(
    gcode: Gcode, server: FakeServer
):
    real_skills = gcode.home / "shared"
    write_skill(real_skills / "linked", "---\ndescription: Via link.\n---\n")
    skills_dir = gcode.project / ".agents" / "skills"
    skills_dir.mkdir(parents=True)
    (skills_dir / "linked").symlink_to(real_skills / "linked")
    # Folder inside a folder
    write_skill(
        skills_dir / "group" / "nested",
        "---\ndescription: Too deep.\n---\n",
    )
    # Folder without SKILL.md
    (skills_dir / "empty").mkdir()
    # A file directly inside skills/
    (skills_dir / "README.md").write_text("Not a skill", encoding="utf-8")
    # A broken link
    (skills_dir / "dangling").symlink_to(real_skills / "missing")

    # Home ~/.agents/skills itself can also be a link to a folder
    home_target = gcode.home / "other-skills"
    write_skill(home_target / "from-home-link", "---\ndescription: Home link.\n---\n")
    (gcode.home / ".agents").mkdir(parents=True, exist_ok=True)
    (gcode.home / ".agents" / "skills").symlink_to(home_target)

    system = system_prompt(gcode, server)

    assert skill_names(system) == ["linked", "from-home-link"]
    assert f"<location>{skills_dir / 'linked' / 'SKILL.md'}</location>" in system
    assert "nested" not in system
    assert "empty" not in system
    assert "README" not in system


def test_no_skills_leaves_the_system_prompt_unchanged(gcode: Gcode, server: FakeServer):
    system = system_prompt(gcode, server)

    assert system.endswith(f"\n\nCurrent folder: {gcode.project}")
    assert "available_skills" not in system


def test_closest_skill_wins_when_two_share_a_name(gcode: Gcode, server: FakeServer):
    (gcode.project / ".git").mkdir()
    gcode.cwd = gcode.project / "shop"
    gcode.cwd.mkdir()
    write_skill(
        gcode.home / ".agents" / "skills" / "deploy",
        "---\ndescription: Personal deploy.\n---\n",
    )
    write_skill(
        gcode.project / ".agents" / "skills" / "deploy",
        "---\ndescription: Root deploy.\n---\n",
    )
    closest = write_skill(
        gcode.cwd / ".agents" / "skills" / "my-deploy",
        "---\nname: deploy\ndescription: Subfolder deploy.\n---\n",
    )

    system = system_prompt(gcode, server)

    assert skill_names(system) == ["deploy"]
    assert "<description>Subfolder deploy.</description>" in system
    assert f"<location>{closest}</location>" in system
    assert "Root deploy." not in system
    assert "Personal deploy." not in system


def test_hidden_skill_is_omitted_and_hides_farther_one_with_same_name(
    gcode: Gcode, server: FakeServer
):
    write_skill(
        gcode.home / ".agents" / "skills" / "release",
        "---\ndescription: Personal release.\n---\n",
    )
    write_skill(
        gcode.project / ".agents" / "skills" / "release",
        "---\ndescription: Project release.\ndisable-model-invocation: true\n---\n",
    )
    write_skill(
        gcode.home / ".agents" / "skills" / "lint",
        "---\ndescription: Lint & check <all>.\n---\n",
    )

    system = system_prompt(gcode, server)

    assert skill_names(system) == ["lint"]
    assert "<description>Lint &amp; check &lt;all&gt;.</description>" in system
    assert "release" not in system


def test_only_hidden_skills_leaves_the_system_prompt_unchanged(
    gcode: Gcode, server: FakeServer
):
    write_skill(
        gcode.project / ".agents" / "skills" / "secret",
        "---\ndescription: Manual only.\ndisable-model-invocation: true\n---\n",
    )

    system = system_prompt(gcode, server)

    assert system.endswith(f"\n\nCurrent folder: {gcode.project}")
    assert "available_skills" not in system


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("# Just markdown\n", "it has no description"),
        ("---\nname: old\n---\n", "it has no description"),
        ("---\ndescription:   \n---\n", "it has no description"),
        ("---\ndescription: Use when: something\n---\n", "YAML"),
        ("---\n- a list\n---\n", "YAML"),
        ("---\nname: unclosed\ndescription: missing end\n", "YAML"),
    ],
)
def test_broken_skill_warns_on_stderr_and_other_skills_still_load(
    gcode: Gcode, server: FakeServer, content: str, reason: str
):
    broken = write_skill(gcode.home / ".agents" / "skills" / "old", content)
    write_skill(
        gcode.home / ".agents" / "skills" / "good",
        "---\ndescription: Still works.\n---\n",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr.startswith(f"Warning: Skipped {broken}: ")
    assert reason in result.stderr
    assert skill_names(server.requests[-1].body["system"]) == ["good"]


def test_unreadable_skill_warns_on_stderr_and_other_skills_still_load(
    gcode: Gcode, server: FakeServer
):
    broken = write_skill(
        gcode.project / ".agents" / "skills" / "locked",
        "---\ndescription: Locked.\n---\n",
    )
    broken.chmod(0)
    write_skill(
        gcode.home / ".agents" / "skills" / "locked",
        "---\ndescription: Personal fallback.\n---\n",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    try:
        result = gcode.run("Say hi")
    finally:
        broken.chmod(0o644)

    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr.startswith(f"Warning: Skipped {broken}: ")
    assert "Permission denied" in result.stderr
    # The broken closer one was skipped, so the personal one still loads
    assert skill_names(server.requests[-1].body["system"]) == ["locked"]


def test_starting_in_home_warns_only_once_for_a_broken_skill(
    gcode: Gcode, server: FakeServer
):
    gcode.cwd = gcode.home
    broken = write_skill(
        gcode.home / ".agents" / "skills" / "old",
        "---\nname: old\n---\n",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr == f"Warning: Skipped {broken}: it has no description\n"


@pytest.mark.parametrize(
    ("typed", "extra"),
    [
        ("/skill:release-notes for v0.2", "\n\nfor v0.2"),
        ("/skill:release-notes", ""),
        (
            "/skill:release-notes\nfor v0.2\ninclude fixes",
            "\n\nfor v0.2\ninclude fixes",
        ),
    ],
)
def test_skill_command_sends_skill_text_in_print_mode(
    gcode: Gcode, server: FakeServer, typed: str, extra: str
):
    skill = write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        """---
name: release-notes
description: Write release notes from the git log.
disable-model-invocation: true
---

Read git log and write release notes.
""",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Notes ready.")

    result = gcode.run(typed)

    expected = (
        f'<skill name="release-notes" location="{skill}">\n'
        f"References are relative to {skill.parent}.\n\n"
        "Read git log and write release notes.\n"
        f"</skill>{extra}"
    )
    assert result.returncode == 0
    assert result.stdout == "Notes ready.\n"
    assert result.stderr == ""
    assert asked(server) == [expected]
    # Hidden Skill is still out of the system prompt
    assert "available_skills" not in server.requests[-1].body["system"]
    # The Session saves what the model got, and --continue works afterwards
    messages = [line["message"] for line in read_session(gcode) if "message" in line]
    assert messages[0] == {"role": "user", "content": expected}

    server.say("Also v0.3.")
    follow_up = gcode.run("--continue", "Add v0.3")
    assert follow_up.returncode == 0
    assert follow_up.stdout == "Also v0.3.\n"
    assert asked(server) == [expected, "Add v0.3"]


@pytest.mark.parametrize(
    "typed",
    ["/skill:missing for v0.2", "/skill:missing", "/skill:", "/skill: release-notes"],
)
def test_unknown_skill_command_goes_to_the_model_as_typed(
    gcode: Gcode, server: FakeServer, typed: str
):
    write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        "---\ndescription: Write release notes.\n---\n\nWrite them.\n",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Okay.")

    result = gcode.run(typed)

    assert result.returncode == 0
    assert result.stdout == "Okay.\n"
    assert result.stderr == ""
    assert asked(server) == [typed]


def test_skill_command_loads_the_closest_skill_when_two_share_a_name(
    gcode: Gcode, server: FakeServer
):
    write_skill(
        gcode.home / ".agents" / "skills" / "release",
        "---\ndescription: Personal.\n---\n\nPersonal body.\n",
    )
    closest = write_skill(
        gcode.project / ".agents" / "skills" / "release",
        "---\ndescription: Project.\ndisable-model-invocation: true\n---\n\nProject body.\n",
    )
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Done.")

    result = gcode.run("/skill:release")

    assert result.returncode == 0
    assert asked(server) == [
        (
            f'<skill name="release" location="{closest}">\n'
            f"References are relative to {closest.parent}.\n\n"
            "Project body.\n"
            "</skill>"
        )
    ]
