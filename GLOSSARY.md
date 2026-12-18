# gcode

gcode is a terminal coding agent: a model works in a loop, calling tools to read, edit and run code until the user's request is done.

## Language

### Conversation structure

**Session** (会话):
One continuous conversation between a user and gcode, from start to exit, made of one or more **Turns**.
_Avoid_: Conversation, chat, thread

**Turn** (轮次):
Everything that happens from one user input until the agent's final reply to it, made of one or more **Steps**.
_Avoid_: Round, exchange, agent run

**Step** (步):
One model call within a **Turn**, together with executing every **Tool Call** that model response requested; parallel Tool Calls in one response are still one Step.
_Avoid_: Iteration, turn (as pi uses it)

**Transcript** (会话记录):
The complete, ordered record of every message in a **Session**.
_Avoid_: History, messages

**Context** (上下文):
What is actually sent to the model for one call: the system prompt, the tool definitions, and messages derived from the **Transcript**.
_Avoid_: Prompt, window

### Tools

**Tool** (工具):
A capability exposed to the model, defined by a name, a description and an input schema.
_Avoid_: Function, command, action

**Tool Call** (工具调用):
A model's request, inside its response, to invoke one **Tool** with specific input.
_Avoid_: Tool use, function call, invocation

**Tool Result** (工具结果):
The output of executing a **Tool Call**, sent back to the model in the next **Step**.
_Avoid_: Observation, tool output

**Approval** (批准):
The user's yes-or-no decision on whether one **Tool Call** may run.
_Avoid_: Confirmation, permission

### Environment

**Workspace** (工作区):
The directory the agent is allowed to read, write and run commands in.
_Avoid_: Project, cwd, repo

**Provider** (模型服务商):
A service that serves models over an API, such as DeepSeek or StepFun.
_Avoid_: Vendor, backend, platform

**Model** (模型):
One specific model offered by a **Provider**, identified by its model id.
_Avoid_: Engine, LLM

### Architecture

**Harness** (智能体外壳):
Everything around a **Model** that turns it into a working agent; gcode as a whole is a Harness, and that is what harness leaderboards compare.
_Avoid_: Framework, scaffold

**Agent Core** (智能体核心):
The domain-agnostic part of the **Harness** that runs **Sessions**, **Turns** and **Steps** and executes **Tools**, with no knowledge of coding or of any **Frontend**; it is meant to be reused by agents in other domains.
_Avoid_: Harness (for this layer only), engine, runtime

**Event** (事件):
A notification the **Agent Core** emits as a **Turn** progresses, such as a **Step** starting or a **Tool Call** finishing.
_Avoid_: Message, callback, signal

**Frontend** (前端):
One way a user drives gcode, such as headless, REPL or TUI, built by rendering the **Agent Core**'s **Events**.
_Avoid_: UI, mode, client
