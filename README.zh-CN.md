# gcode

[English](README.md) | 简体中文

gcode 是一个终端里的编程智能体：模型在一个循环里调用工具，读代码、改代码、运行代码，直到完成你的请求。

gcode 还在早期开发阶段。第一个里程碑正在进行：一个带 read、write、edit、bash 四个工具的最小智能体循环。目前 `gcode` 命令只能打印帮助和版本号。

## 安装

gcode 需要 [uv](https://docs.astral.sh/uv/)。uv 会自动安装合适的 Python（3.12 或更新版本）。

```sh
uv tool install git+https://github.com/jimpablo/gcode
gcode --help
```

## 开发

```sh
git clone https://github.com/jimpablo/gcode
cd gcode
uv sync
uv run gcode --help
```

`uv sync` 会创建 `.venv`，装好 gcode 和开发工具，版本由 `uv.lock` 锁定。`uv run` 在这个环境里运行命令。

CI 会跑下面这些检查，推送前请先在本地跑一遍：

```sh
uv run ruff check
uv run ruff format --check
uv run ty check
uv run lint-imports
uv run pytest
```

标记为 `live` 的测试会调用真实的模型服务商，需要 API key。它们默认跳过，用 `uv run pytest -m live` 运行。

用 [pre-commit](https://pre-commit.com/) 装一次 git 钩子（比如先 `uv tool install pre-commit`），然后运行 `pre-commit install`。这些钩子会检查并格式化你的改动、检查拼写、按 Conventional Commits 检查提交信息，并拒绝直接提交到 `main`。

## 许可证

[MIT](LICENSE)
