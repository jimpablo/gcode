# gcode

用 Python 写的 coding agent，分层和名字照着 [pi](https://github.com/earendil-works/pi)。现在只有项目骨架，功能还在做，进度见 [Issues](https://github.com/jimpablo/gcode/issues)。

## 安装

先装好 [uv](https://docs.astral.sh/uv/getting-started/installation/)，它会自动准备合适的 Python。然后运行：

```sh
git clone https://github.com/jimpablo/gcode.git
cd gcode
uv sync
uv run gcode --help
```

## 开发

改完代码后，用一条命令跑完所有检查：

```sh
make check
```

它依次检查代码规范（ruff）、类型（ty）、分层（import-linter）和测试（pytest），有一项失败就停下。每个 PR 也会自动跑这条命令。

代码分三层，只能从上往下引用：

| 层 | 负责什么 |
| --- | --- |
| `coding_agent` | 把通用的 agent 变成会写代码的产品 |
| `agent` | 反复问模型、执行工具 |
| `ai` | 只管和模型通信 |

术语见 [GLOSSARY.md](GLOSSARY.md)。
