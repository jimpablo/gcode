# Three layers in one distribution, with our own message types

gcode ships as one Python distribution holding three top-level packages with a strict one-way dependency: `gcode_coding` → `gcode_agent` → `gcode_llm`. `gcode_llm` talks to **Providers** and defines gcode's own provider-neutral message types (shaped like Anthropic Messages content blocks). It is the only package that imports a provider SDK. `gcode_agent` is the **Agent Core**: Sessions, Turns, Steps, the Tool interface and the Event stream, with no knowledge of coding or of any terminal UI library. `gcode_coding` holds the coding tools, prompts, Workspace handling and every **Frontend**. import-linter enforces the layering in CI.

We chose this because supporting many Providers (as pi and opencode do) is a firm goal, the Agent Core should be reusable for agents outside coding, and Transcripts will be persisted. If provider SDK types leaked into the core or into saved Transcripts, adding a second Provider would mean migrating old Sessions. Most production harnesses we studied (pi, opencode, Codex, goose, OpenHands SDK, deepseek-harness) isolate the model-call layer the same way. Claude Code and gemini-cli are the exceptions.

## Considered Options

- **Subpackages of one `gcode` package** (`gcode.llm`, `gcode.agent`, ...): extracting a layer later would force import renames everywhere.
- **Separate distributions in a uv workspace now** (pi, kimi-cli): real reuse, but several pyproject files and versions to maintain before any second consumer exists. We will split along these package boundaries, a packaging-only change, when another project actually depends on the Agent Core.
- **Use the Anthropic SDK types directly in the core**: less code in M1, but it ties the core and persisted Transcripts to one Provider's wire format.
