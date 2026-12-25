"""像用户一样启动真正的 gcode 命令，检查看得到的结果。"""

import subprocess
import sys
from pathlib import Path

# uv 把 gcode 命令和 python 装在同一个文件夹里
GCODE = Path(sys.executable).parent / "gcode"


def test_help_shows_usage():
    result = subprocess.run(
        [GCODE, "--help"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert "usage: gcode" in result.stdout
