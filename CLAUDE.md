# gcode

## Agent skills

### Issue tracker

Issues live in GitHub Issues for `jimpablo/gcode`, managed via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Conventions

- Language:
  - English for code, comments, commit messages, issues, PRs, `GLOSSARY.md`, ADRs and `README.md`.
  - Chinese for learning notes under `docs/learning/` and for `README.zh-CN.md`, the Chinese translation of `README.md`. Each README links to the other at the top; when `README.md` changes, update `README.zh-CN.md` in the same PR.
  - Only the README is multilingual. Every other document has one language.
  - In `GLOSSARY.md`, follow each English term with its Chinese name in parentheses, e.g. **Turn** (轮次).
- Commit messages follow Conventional Commits; reference the issue (`Closes #N`) when there is one.

## Principles

- Start with the simplest design that works. Add a feature or abstraction only when it has a concrete reason: a real need, a measured eval gain, or a skill employers ask for. Never add one just because a reference project has it. Study mature projects to understand *why* they made a choice, then decide for gcode.
- The owner is learning. Code is mostly written by agents, so the owner must be able to read and explain every merged line.

## Workflow

- One branch and one PR per issue. Merge (squash) only when CI is green.
- Every ticket states its learning goals and the reference implementations to compare against.
- Every PR description explains the design and compares it with those reference implementations: what is the same, what differs, and why.
- PRs that touch `gcode_llm`, `gcode_agent`, the tool protocol or context management merge only after the owner has explained the change back in their own words.
- At the end of each milestone, write a learning note in `docs/learning/` (in Chinese).
