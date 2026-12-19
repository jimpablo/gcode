# gcode

[English](README.md) | 简体中文

gcode 是一个终端里的编程智能体：模型在一个循环里调用工具，读代码、改代码、运行代码，直到完成你的请求。

gcode 还在早期开发阶段。第一个里程碑正在进行：一个带 read、write、edit、bash 四个工具的最小智能体循环。目前 `gcode` 命令只能打印帮助和版本号。

## 安装

gcode 需要 [uv](https://docs.astral.sh/uv/)。uv 会自动安装合适的 Python（3.14 或更新版本）。

```sh
uv tool install git+https://github.com/jimpablo/gcode
gcode --help
```

## 开发

```sh
git clone https://github.com/jimpablo/gcode
cd gcode
uv sync
uv run pre-commit install
uv run gcode --help
```

`uv sync` 会创建 `.venv`，装好 gcode 和开发工具，版本由 `uv.lock` 锁定。`uv run` 在这个环境里运行命令。

`uv run pre-commit install` 会安装 git 钩子，由 [pre-commit](https://pre-commit.com/) 运行。这些钩子会检查并格式化你的改动、检查拼写、按 Conventional Commits 检查提交信息，并拒绝直接提交到 `main`。

推送前，在本地跑一遍和 CI 相同的检查：

```sh
make check
```

`make check` 会先运行 `make lint`，再运行 `make test`。每个目标具体跑什么，见 `Makefile`。

CI 还会按 Conventional Commits 检查每个 pull request 的标题，因为 squash 合并时，这个标题会成为 `main` 上的提交标题。

标记为 `live` 的测试会调用真实的模型服务商，需要 API key。它们默认跳过，用 `uv run pytest -m live` 运行。

## 许可证

[MIT](LICENSE)
