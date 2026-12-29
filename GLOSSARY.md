# gcode

gcode is a coding agent written in Python. It has the same three layers as pi: `ai`, `agent` and `coding_agent`.

## Language

### Layers

**AI layer** (`ai`):
The bottom layer. It only talks to models, and does not know about agents.
_Avoid_: LLM layer, model layer

**Agent layer** (`agent`):
The middle layer. It keeps asking the model and running tools, and does not know which tools there are.
_Avoid_: loop layer

**Coding Agent layer** (`coding_agent`):
The top layer. It turns the general **Agent layer** into a coding product.
_Avoid_: product layer

### Models

**Api**:
The format of the requests to a model and of its replies, such as Anthropic Messages. Several **Providers** can use the same **Api**.
_Avoid_: protocol

**Provider**:
A service that offers **Models** at its own address and with its own key, such as DeepSeek.
_Avoid_: vendor, platform

**Model**:
One specific model from a **Provider**, together with the **Api** it uses.

**Effort**:
How hard a **Model** should think before it answers, in five levels from `low` to `max`. When the user picks none, the **Provider** decides.
_Avoid_: thinking level, reasoning

### Running

**Agent**:
The part of the **Agent layer** that remembers the conversation, and starts and stops **Runs**.
_Avoid_: harness (that is all of gcode: everything around the **Model**)

**Run**:
Everything from one user message until the agent stops. It is made of one or more **Turns**. **Steering Messages** can join it on the way.
_Avoid_: task, session

**Turn**:
One reply from the model, together with running all the tools it asks for. A reply that failed and its **Retries** count as one **Turn**.
_Avoid_: step

**Steering Message**:
A user message that is sent during a **Run** and goes in after the current **Turn**. The **Run** goes on with it.
_Avoid_: interruption, follow-up

**Retry**:
Asking the model again after a request failed. It belongs to the same **Turn**.
_Avoid_: resend, reconnect

**Abort**:
Stopping a **Run** halfway. The current reply or tool is stopped and cleaned up first, and then the **Run** ends in the usual order.
_Avoid_: cancel (only for stopping one asyncio task)

**Session**:
A saved conversation, made of one or more **Runs**. It can go on after gcode has quit.
_Avoid_: chat log, transcript, history

**Assistant Message Event**:
A notice from the **AI layer** about how far one reply has come, such as a new piece of text. The **Agent layer** receives it and sends its own **Agent Event**.
_Avoid_: event (on its own)

**Agent Event**:
A notice from the **Agent layer** about what just happened in a **Run**, such as the start of a **Turn**.
_Avoid_: event (on its own)

**Tool Definition**:
Everything the **Coding Agent layer** says about one tool: how to run it, the rules for the model when using it, and what its box shows in **Interactive Mode**.
_Avoid_: tool description, tool config

**Tool Call**:
One request from the model to use a tool, as part of its reply. The **Agent layer** carries it out.
_Avoid_: function call

**Tool Result**:
What the model gets back after a **Tool Call**, whether it worked or failed.
_Avoid_: tool output

**Context File**:
A file, such as `AGENTS.md`, that tells the model the rules of a project or of the user.
_Avoid_: rules file, memory file

**Skill**:
A folder with written instructions for one kind of work. The model first sees only its name and description, and reads the rest when a task needs it.
_Avoid_: plugin, command, prompt template

### Ways to use gcode

**Print Mode**:
One command that does one **Run**, prints only the final answer, and exits.
_Avoid_: CLI mode, command-line version (the TUI starts from the command line too)

**Interactive Mode**:
A conversation in a full-screen terminal interface (TUI), with any number of **Runs**.
_Avoid_: REPL
