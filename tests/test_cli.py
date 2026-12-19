import subprocess
import sysconfig
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gcode_coding.cli import app

runner = CliRunner()

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"
DECLARED_VERSION = tomllib.loads(PYPROJECT.read_text())["project"]["version"]


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_prints_usage_and_exits_0(flag: str) -> None:
    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout


@pytest.mark.parametrize("flag", ["-V", "--version"])
def test_version_prints_the_declared_version_and_exits_0(flag: str) -> None:
    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert result.stdout == f"gcode {DECLARED_VERSION}\n"


def test_unknown_option_is_a_usage_error_with_exit_code_2() -> None:
    result = runner.invoke(app, ["--no-such-option"])

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "No such option" in result.stderr


def test_installed_gcode_command_runs() -> None:
    # The console script in this environment's scripts directory, not whatever
    # `gcode` comes first on PATH (for example one installed with `uv tool`).
    gcode = Path(sysconfig.get_path("scripts")) / "gcode"

    result = subprocess.run(
        [gcode, "--version"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert result.stdout == f"gcode {DECLARED_VERSION}\n"
