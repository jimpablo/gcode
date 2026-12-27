# gcode

gcode 是一个照着 pi 的分层、用 Python 写的 coding agent。

## Language

### 分层

**AI 层**（`ai`）：
最底下的一层，只管和各种 AI 模型通信，不知道有 agent。对应 pi 的 `ai` 包。
_Avoid_: LLM 层、模型层

**Agent 层**（`agent`）：
中间的一层，反复问模型、执行工具，不知道具体有哪些工具。只依赖 **AI 层**。
_Avoid_: 循环层

**Coding Agent 层**（`coding_agent`）：
最上面的一层，把通用的 **Agent 层** 变成会写代码的产品。
_Avoid_: 产品层

### 模型

**Api**：
和模型通信的格式，规定请求和回复怎么写，例如 Anthropic Messages。多个 **Provider** 可以用同一种 **Api**。
_Avoid_: 协议

**Provider**：
提供模型的服务商，有自己的地址和 key，例如智谱、DeepSeek。
_Avoid_: 厂商、平台

**Model**：
某个 **Provider** 提供的一个具体模型，并且说明自己用哪种 **Api**。

### 运行

**Run**：
从用户说一句话，到 agent 停下来的整个过程，由一个或多个 **Turn** 组成。
_Avoid_: 任务、会话

**Turn**：
模型回复一次，加上执行它在这次回复里要的全部工具。
_Avoid_: 步骤、Step

**Abort**：
中途停下一个 **Run**。正在进行的回复或工具先停下来并收拾干净，然后 **Run** 照常按顺序结束。
_Avoid_: cancel（只用来说停下一个 task）

**Assistant Message Event**：
**AI 层** 在模型回复到达时对外发出的通知，说明这一次回复到哪了，例如又来了一小段文字。**Agent 层** 收到它，再发出自己的 **Agent Event**。
_Avoid_: 事件（单独使用时）

**Agent Event**：
**Agent 层** 在 **Run** 过程中对外发出的通知，说明刚刚发生了什么，例如某个 **Turn** 开始了。
_Avoid_: 事件（单独使用时）

**Tool Definition**：
**Coding Agent 层** 对一个工具的完整介绍：怎么执行，模型使用时要守哪些规则。**Agent 层** 只管执行，不看规则。
_Avoid_: 工具说明、工具配置

**Context File**：
用户写给 agent 看的说明文件，例如 `AGENTS.md`，告诉模型这个项目或这个用户的规矩。
_Avoid_: 规则文件、记忆文件

**Tool Call**：
模型在回复里提出的一次工具请求。模型只提要求，由 **Agent 层** 执行。
_Avoid_: 函数调用

**Tool Result**：
一个 **Tool Call** 执行后交还给模型的结果，成功或失败都算。
_Avoid_: 工具输出

### 使用方式

**Print Mode**：
一条命令完成一个 **Run**，只打印最后的回答，然后退出。
_Avoid_: CLI 模式、命令行版（TUI 也是从命令行启动的）

**Interactive Mode**：
在全屏终端界面（TUI）里连续对话，可以进行多个 **Run**。
_Avoid_: REPL
