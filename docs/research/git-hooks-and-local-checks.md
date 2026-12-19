# Git hooks and a local "check everything" command

Research date: 2026-12-18. Facts only; the decision belongs to the project owner.
Reference-repo paths are relative to the reference-repos checkout root. Web facts link to
the sources in section 6.

## 1. The question

How should gcode run (1) git hooks and (2) one local command that runs the same checks as CI
(ticket #12)? Should it keep pre-commit or switch to prek, lefthook, Make, just, a script,
poethepoet, a uv-native feature, or nothing? If it keeps a hook tool, should the tool be a global
`uv tool install`, a project dev dependency (`uv add --dev`), or something else?

gcode today: pre-commit 4.x installed with `uv tool install pre-commit`, not in `pyproject.toml`.
`.pre-commit-config.yaml` runs conventional-pre-commit (commit-msg), seven pre-commit-hooks v6.0.0
hooks, ruff-pre-commit v0.17.8 (`ruff-check --fix`, `ruff-format`) and typos v1.53.0. CI runs
`uv sync --locked`, then `ruff check`, `ruff format --check`, `ty check`, `lint-imports` and
`pytest` through `uv run`, on Python 3.12 and 3.14. CI runs neither pre-commit nor typos. The ruff
version in `uv.lock` is 0.17.8, equal to the hook `rev` (kept equal by hand, per the config comment).

## 2. Key findings

- No Python reference repo uses a uv-native task feature, because none exists: uv issue #5903
  ("Using `uv run` as a task runner") is open with the `needs-design` label. uv 0.14.0 has only
  preview `uv format` (Ruff formatter) and preview `uv check` (ty), not user-defined tasks. [S14–S17]
- 6 of the 14 Python repos surveyed use no git-hook tool at all (tau, FreeHand, mini-harness,
  openworker, learn-claude-code, nanobot). They list the checks in CONTRIBUTING and run them
  directly in CI.
- Among the 8 that use hooks: pre-commit 5 (mistral-vibe, mini-swe-agent, deepagents, OpenHands
  SDK, aider), prek 1 (kimi-cli, archived), lefthook 1 (hermes-agent), and a custom
  `.githooks` directory set as `core.hooksPath` 1 (octop).
- 4 of the 5 pre-commit repos install it as a **dev dependency** (mistral-vibe, OpenHands SDK,
  mini-swe-agent, aider; octop also lists it). Global installs appear in kimi-cli
  (`uv tool install prek` from a Makefile target) and deepagents (docs say `uv tool install
  pre-commit` or pipx; its Makefile runs `uvx pre-commit@4.6.0`).
- The most common way to get "one command, same as CI" is a **Makefile or justfile target that
  both the hook and CI call** (kimi-cli, deepagents, octop, hermes-agent partly, codex for
  formatting) or a **package-manager script** (pi `npm run check`, deepseek-harness
  `pnpm run check:ci`). Three Python repos instead make **pre-commit the CI runner**
  (mistral-vibe, OpenHands SDK, aider) and run pytest separately.
- Only deepagents lints commit messages locally (conventional-pre-commit, like gcode). Four repos
  lint **PR titles** in CI instead (deepagents, kimi-cli, kimi-code, opencode). On GitHub, a
  squash merge of a 2+-commit PR uses the PR title as the commit title by default. [S24]
- pre-commit 4.7.0 (2026-10-12) is maintained. Its maintainer declined to document uv
  installs (issue #3506). `pre-commit install` hard-codes the installing interpreter
  (`INSTALL_PYTHON=sys.executable`) into `.git/hooks/*`. If that path stops existing, the hook
  falls back to `pre-commit` on `PATH`, or the commit fails. [S1–S3]
- prek 0.6.1 (2026-12-07) reads `.pre-commit-config.yaml` unchanged. The only documented
  unimplemented command is `pre-commit hazmat`. It uses uv for Python hook environments and has
  Rust-native "fast path" versions of all seven pre-commit-hooks ids gcode uses. It is still 0.x,
  with "Breaking changes" sections in minor releases (e.g. 0.6.0). It lists CPython, FastAPI,
  Ruff, ty and Typer as adopters. [S6–S9]
- Astral's own hook repos now document both tools: ruff-pre-commit and ty-pre-commit each have
  a "Using … with prek" section. ty-pre-commit runs uv's preview `uv check` on the whole project
  and does not pass filenames. [S18, S19]
- Issue #12's constraint ("works right after `uv sync`, with nothing installed beyond uv and what
  a stock macOS or Linux machine already has") is met by: a script; Make (GNU Make is on GitHub's
  Ubuntu images and at `/usr/bin/make` on macOS); poethepoet, pre-commit or prek as dev
  dependencies. It is not met by just unless just is installed separately. [S20–S23]

## 3. Reference-repo survey

### Python repos

| Repo | Hook tool (config) | How a contributor installs it | What the hooks run | CI runs the hook tool? | One "check everything" command; does CI call it? | Commit-message lint |
|---|---|---|---|---|---|---|
| coding-agents/tau | none | — | — | No; `.github/workflows/ci.yml` runs `uv run pytest`, `ruff check`, `ruff format --check`, `mypy` | None; `CONTRIBUTING.md` lists the `uv run` commands | none |
| coding-agents/kimi-cli (archived) | prek; `.pre-commit-config.yaml` with two `repo: local` hooks | `make prepare` → `install-prek`: `uv tool install prek`, `uv tool run prek install` (`Makefile`) | `make format-kimi-cli` (ruff fix + format), `make check-kimi-cli` (ruff, format check, pyright, ty non-blocking) | No | `make check` / `make test`; yes, CI runs `make check-kimi-cli`, `make test-kimi-cli` (`.github/workflows/ci-kimi-cli.yml`) | PR title regex via thehanimo/pr-title-checker (`.github/pr-title-checker-config.json`); typos as a CI action (`.github/workflows/typos.yml`) |
| coding-agents/mistral-vibe | pre-commit + pre-commit-uv; `.pre-commit-config.yaml` | dev group in `pyproject.toml` (`pre-commit`, `pre-commit-uv`, `typos`); optional `uv run pre-commit install` (`CONTRIBUTING.md`) | action-validator, file hygiene, pyright, ruff check/format, typos, a local hook calling `make lint_test` (Rust) | Yes: `uv run pre-commit run --all-files --show-diff-on-failure` (`.github/workflows/ci.yml`); pytest is a separate job | `uv run pre-commit run --all-files` for lint (`CONTRIBUTING.md`); same as CI's lint job | none found |
| coding-agents/FreeHand | none | — | — | No; CI runs `pyflakes` and `pytest` (`.github/workflows/ci.yml`) | None; `CONTRIBUTING.md` lists two `uv run` commands | none found |
| coding-agents/mini-swe-agent | pre-commit; `.pre-commit-config.yaml` with a `ci:` block (pre-commit.ci) | `pre-commit` in the `dev` extra (`pyproject.toml`); `docs/contributing.md`: `pip install pre-commit && pre-commit install` | file hygiene, typos, ruff + ruff-format, prettier | Not in Actions; the `ci:` block configures pre-commit.ci. Actions run pytest and pylint (`.github/workflows/pytest.yaml`, `pylint.yaml`) | none | none |
| coding-agents/mini-harness | none | — | — | No; `uv run pytest -q` (`.github/workflows/tests.yml`) | none | none |
| coding-agents/openworker | none | — | — | No; CI runs pytest (`.github/workflows/ci.yml`) | None; `CONTRIBUTING.md` lists pytest commands | none |
| coding-agents/deepagents | pre-commit; `.pre-commit-config.yaml`, plus `.githooks/pre-push` registered as a pre-commit hook | `uv tool install pre-commit` (or pipx), `pre-commit install --install-hooks` (`libs/DEVELOPMENT.md`); `libs/Makefile` uses `PRE_COMMIT ?= uvx pre-commit@4.6.0` | commit-msg conventional-pre-commit; hygiene; local hooks calling `make -C libs/<pkg> format lint` (ruff + ty); lockfile/version checks; pre-push branch name | Partly: `make -C libs hygiene` runs six pre-commit hooks on changed files (`.github/workflows/ci.yml`); lint and tests run as `make lint` / `make test` (`_lint.yml`, `_test.yml`) | Per-package `make lint`, `make test` (`libs/deepagents/Makefile`); yes | conventional-pre-commit (commit-msg) + PR title via amannn/action-semantic-pull-request (`.github/workflows/pr_lint.yml`) |
| coding-agents/OpenHands/software-agent-sdk | pre-commit; `.pre-commit-config.yaml` (yamlfmt + `repo: local` hooks whose entry is `uv run …`) | `pre-commit` in the dev group (`pyproject.toml`); `make build` runs `uv sync --dev` and `uv run pre-commit install` (`Makefile`) | ruff format/check, pycodestyle, pyright, custom architecture checks | Yes: `uv run pre-commit run --all-files --show-diff-on-failure` (`.github/workflows/precommit.yml`); tests separate (`tests.yml`) | `make pre-commit` = `uv run pre-commit run --all-files`; same as CI | none found |
| coding-agents/aider (stale) | pre-commit; `.pre-commit-config.yaml` | `requirements/requirements-dev.in`; `pre-commit install` marked optional (`CONTRIBUTING.md`) | isort, black, flake8, codespell | Yes: `pre-commit run --all-files` (`.github/workflows/pre-commit.yml`) | none beyond that | none |
| coding-agents/learn-claude-code (teaching) | none | — | — | No; `python -m pytest tests -q` (`.github/workflows/test.yml`) | none | none |
| personal-agents/hermes-agent | lefthook; `lefthook.yml` | npm devDependency `lefthook` 2.2.4; the `prepare` script runs `lefthook install` (`package.json`); hooks start through `scripts/run-lefthook` | pre-commit: ruff and oxlint on staged files; pre-push: `just pre-push` (lint, typecheck, guards) | No | `just check`, "every blocking lint check CI runs" (`CONTRIBUTING.md`); CI runs `just check --only health` plus other steps (`.github/workflows/lint.yml`) | none found |
| personal-agents/nanobot | none | — | — | No; CI runs ruff, basedpyright, pytest (`.github/workflows/ci.yml`) | None; `CONTRIBUTING.md` lists the commands | none found |
| personal-agents/octop (5 subrepos) | custom `.githooks/pre-commit` via `core.hooksPath`; 3 subrepos also keep a `.pre-commit-config.yaml` (ruff-pre-commit v0.4–v0.8) | `make install-hooks` → `git config core.hooksPath .githooks` (`octop-harness/Makefile`); `pre-commit` also in 3 subrepos' dev deps | `make all` (format, lint, typecheck, test); `Octop` runs a change-aware `make precommit` | No; CI runs `make lint`, `make typecheck`, `make test` (`octop-harness/.github/workflows/ci.yml`) | `make all`; CI calls its component targets | none found |

pre-commit refuses to install while `core.hooksPath` is set [S2]. So in an octop clone that ran
`make install-hooks`, the YAML configs are not wired to git.

### Non-Python production repos (contrast)

| Repo | Hook tool | What the hooks run | One command; does CI call it? | Commit-message / PR-title lint |
|---|---|---|---|---|
| coding-agents/pi | `.husky/pre-commit`, but no husky package: `scripts/git-hooks.mjs` (npm `prepare`) sets `core.hooksPath .husky` | lockfile check, `npm run check` (format, lint, typecheck), restage | `npm run check`; yes (`.github/workflows/ci.yml`) | none found |
| coding-agents/opencode | husky 9.1.7 (`"prepare": "husky"`), `.husky/pre-push` | bun version check, `bun run lint:changed`, `bun run check` | `bun run check`; CI runs its parts (`bun run lint`, `typecheck:tsc`) in `check.yml` | PR title regex (`.github/workflows/triage-pr-standards.yml`) |
| coding-agents/codex | none | — | `justfile`: `fmt`, `fmt-check`, `clippy`, `test`; CI runs `just fmt-check` (`repo-checks.yml`) | codespell workflow (spelling only) |
| coding-agents/gemini-cli | husky + lint-staged | `npm run pre-commit` → lint-staged (prettier, eslint --fix) | `npm run preflight` (`CONTRIBUTING.md`); CI runs individual scripts, not preflight (`ci.yml`) | none found |
| coding-agents/qwen-code (fork of gemini-cli) | husky + lint-staged; pre-push file-size check | lint-staged; `scripts/pre-push.mjs` | `npm run preflight`; CI runs `node scripts/lint.js --…` steps | none found |
| coding-agents/kimi-code | husky (`.husky/install.mjs` from `prepare`) + lint-staged | `pnpm lint-staged` (comment check, oxlint) | `pnpm run lint`; CI runs it (`ci.yml`) | PR title via thehanimo/pr-title-checker |
| coding-agents/goose | none; `just` comes from Hermit (`bin/just`) | — | `just check-everything` (cargo fmt, clippy, UI lint); CI runs `cargo fmt --check` etc. directly | `CONTRIBUTING.md` asks for Conventional Commit PR titles; no enforcing workflow found |
| coding-agents/crush | none | — | `Taskfile.yaml` (`task lint`, `task test`); CI uses golangci-lint-action directly | none |
| coding-agents/cline | husky + lint-staged | gitleaks, then lint-staged in `apps/vscode` | `bun run check`; CI runs `bun run lint`, `bun run test` (`sdk-test.yml`) | none |
| coding-agents/deepseek-harness | lefthook (npm devDependency, `postinstall` runs `scripts/install-lefthook.mjs`) | staged oxlint, `git diff --cached --check`, generated-file checks; pre-push `pnpm run typecheck` | `pnpm run check:ci`; yes (`ci-master.yml`) | none found |
| coding-agents/ZCode | husky; `.husky/pre-push` → `pnpm run verify:pre-push` | lint, schema, architecture, affected tests | no workflows in the synced snapshot | none found |

### Patterns

- **Hooks call the project's own command** instead of carrying separate tool definitions:
  kimi-cli (`make check-kimi-cli`), deepagents (`make -C libs/<pkg> format lint`), octop
  (`make all`), pi (`npm run check`), hermes-agent (`just …`), mistral-vibe for its Rust part.
  OpenHands SDK instead writes `repo: local` hooks with `entry: uv run …`, so tool versions come
  from `uv.lock`.
- **Hooks are often a fast subset; CI owns the full gate.** deepseek-harness `lefthook.yml`:
  "Keep these local checkpoints fast; CI owns the full repository-wide gate matrix." Octop's hook
  runs testmon-scoped tests, and its CI runs everything. Only octop's hooks run the full test suite.
- **CI runs the hook tool itself** in mistral-vibe, OpenHands SDK and aider. mini-swe-agent uses
  pre-commit.ci, and deepagents runs only its hygiene hooks. Everyone else runs the checks
  directly or through Make, just or npm.
- **Spelling** is checked by typos (mistral-vibe, mini-swe-agent, kimi-cli in CI) or codespell
  (aider, codex in CI).
- **JS repos** converge on husky (+ lint-staged) or lefthook as npm devDependencies, installed
  automatically by `prepare`/`postinstall`. Python has no equivalent auto-install hook, so Python
  repos use a Makefile target (`make prepare`, `make build`, `make install-hooks`) or a
  CONTRIBUTING step.

## 4. The tools

### pre-commit

- Latest **4.7.0 (2026-10-12)**. 2026 releases: 4.6.0 (04-21), 4.6.1 (07-21), 4.6.2 (08-10),
  4.7.0. The repo is active (last push 2026-12-11) and not archived. [S1]
- Install methods on pre-commit.com: `pip install pre-commit`; "In a python project, add the
  following to your requirements.txt (or requirements-dev.txt)"; or a 0-dependency zipapp. [S4]
  Its maintainer rejected adding uv to the docs: "no thanks. there are a million different python
  tools for installation and I don't intend to cover any of them" (issue #3506). A request to use
  uv for hook environments (#3222) was closed. [S3]
- PyPI dependencies: cfgv, identify, nodeenv, pyyaml, virtualenv. Requires Python >= 3.11. [S25]
- 4.4.0 added `language: unsupported` as an alias for `language: system`, which "will
  eventually be deprecated". [S1]
- **How the hook binds to an interpreter.** `pre-commit install` writes
  `INSTALL_PYTHON={sys.executable}` into `.git/hooks/<type>`. The script runs
  `"$INSTALL_PYTHON" -mpre_commit` if that file is executable. Otherwise it runs `pre-commit` from
  `PATH`, or prints "`pre-commit` not found. Did you forget to activate your virtualenv?" and
  exits 1. [S2] So with `uv tool install`, the hook points at the uv tool environment's Python.
  With a dev dependency plus `uv run pre-commit install`, it points at that checkout's
  `.venv/bin/python`. Deleting that environment breaks commits unless `pre-commit` is on `PATH`.
- Git keeps hooks in `$GIT_COMMON_DIR/hooks`, so all worktrees of a clone share them. [S26] With
  a dev-dependency install, commits in every worktree use the `.venv` of the checkout that ran
  `install`.
- `pre-commit install` refuses to run when `core.hooksPath` is set ("Cowardly refusing…"). [S2]
- CI: the docs suggest `pre-commit run --all-files` as a CI step. [S4] `pre-commit/action` is
  "in maintenance-only mode", pointing users to pre-commit.ci. [S5]
- **pre-commit-uv** (tox-dev, 4.4.7, 2026-12-15) patches pre-commit to create hook environments
  with uv. Install: `uv tool install pre-commit --with pre-commit-uv --force-reinstall`. Its
  README benchmark: `install-hooks` 1.30 ± 0.31x faster. It does not speed up hook execution.
  mistral-vibe uses it. [S10]
- **pre-commit.ci** is "always … free for open source repositories". It autofixes PRs and
  autoupdates hook revs weekly by default; the `ci:` keys are `skip`, `autofix_prs` and
  `autoupdate_schedule`. GitHub only. [S11] It cannot install dependencies for
  local/system/script hooks (open issue pre-commit-ci/issues#13). An issue titled "Document lack
  of network access at runtime" was closed with "I'd rather not document it so publicly" (#249). [S12]

### prek

- Latest **v0.6.1 (2026-12-07)**. MIT, repo created 2024-10, written in Rust. The README says
  "Although prek is pretty new…". The changelog has "Breaking changes" sections in 0.x minor
  releases (e.g. 0.6.0). I found no stability or versioning policy in `docs/`. [S6, S9]
- **Compatibility.** "Existing `.pre-commit-config.yaml` … files work in `prek`", as do existing
  hook repos and their manifests. Subcommands keep their names (some maintenance commands get
  hidden aliases). "Not implemented: `pre-commit hazmat`." One intentional divergence: file
  identification prefers extensions over filename prefixes. Prek-only keys (`priority`,
  `stage_fixed`, `repo: builtin`, `prek.toml`) do not work in upstream pre-commit. To migrate:
  replace `pre-commit` with `prek` in commands and run `prek install` once. "Hooks generated by
  pre-commit are replaced automatically." [S7]
- **Differences.** A single binary with no runtime dependencies (the PyPI wheel has none [S25]).
  It uses uv for Python environments: it finds `uv` on `PATH` or auto-installs it
  (`PREK_UV_SOURCE=none` disables that). Toolchains and environments are shared across hooks.
  Hooks can run in parallel by `priority`. It has workspace (monorepo) mode, `prek.toml`, and
  `prek update --cooldown-days`. [S7, S8]
- **Built-in hooks.** An automatic fast path runs Rust versions of pre-commit-hooks while the
  YAML stays upstream-compatible. The list includes all seven ids gcode uses: no-commit-to-branch,
  trailing-whitespace, end-of-file-fixer, check-yaml, check-toml, check-merge-conflict,
  check-added-large-files. prek "will still clone the repository and create the environment"
  for fallback. [S8]
- **Hook binding.** The shim sets `PREK=<path of the installing binary>` and falls back to
  `prek` on `PATH`, the same model as pre-commit. `prek install --hook-command 'uv tool run prek'`
  replaces it with a custom launcher. On Git ≥ 2.54, `--scope worktree|repo|global` controls
  where the hook is installed. [S6, S9]
- **Install.** Standalone installer; PyPI: "`uv tool install prek` (recommended)", `uvx prek`,
  `uv add --dev prek`, pip, pipx; Homebrew, mise, cargo, npm `@j178/prek`, Nix, conda,
  Scoop, winget. CI: `j178/prek-action` runs `prek run --all-files`. [S6]
- **Listed adopters** (README, stars as of 2026-10-08): CPython, Apache Airflow, FastAPI, Ruff,
  ty, Typer, Home Assistant, Sentry, Matplotlib, PDM, attrs, Kimi CLI (archived), OpenClaw,
  among others. [S6]

### lefthook and husky

- **lefthook** v2.3.3 (2026-12-14): "A Git hooks manager for Node.js, Ruby, Python and many other
  types of projects", a Go single binary. Python installs: `python -m pip install --user
  lefthook`, `uv add --dev lefthook`, `pipx install lefthook`. Config `lefthook.yml`; jobs are
  commands (`run:`) against tools the project already provides (as in hermes-agent's and
  deepseek-harness's `lefthook.yml`). [S13] hermes-agent's `scripts/run-lefthook` documents a
  pitfall: lefthook's stock hook can fall back to `uv run lefthook`, which syncs `.venv`.
- **husky** v9.1.7 (2024-11-18): an npm devDependency whose `prepare` script sets
  `core.hooksPath` to `.husky/_`; it has no Python install path. [S13b]

### uv: is there a task runner?

- **No.** Issue #5903 "Using `uv run` as a task runner" has been open since 2024-08-08, with
  labels `enhancement` and `needs-design` and 258 comments. Maintainer, 2025-01-09: "I'm working
  on scheduling design and implementation of this feature on the uv roadmap". Maintainer,
  2025-09-30: "this isn't a feature we're going to accept a contribution on … we need to do a
  lot of design work first." #19918 ("project-local task aliases in pyproject.toml") was closed
  as a duplicate on 2026-07-01. [S14]
- The changelogs through **0.14.0 (2026-12-17)** add no task or scripts table. [S15] What exists:
  `uv run <cmd>`; **`uv format`** ("Formats Python code using the Ruff formatter … same behavior
  as running `ruff format`"), experimental since 0.8.x; **`uv check`** ("Currently, this type
  checks Python code using ty"), added in 0.11.18 (2026-06-01) under Preview. Both are still on
  the preview-features list (`format-command`, `check-command`). [S15–S17]
- uv's tools guide: if a tool needs the project installed (pytest, mypy), use `uv run`, not
  `uvx`. [S16b]

### poethepoet, just, make

- **poethepoet** v0.49.0 (2026-10-14): "A batteries included task runner that works well with
  poetry or uv". Tasks live in `[tool.poe.tasks]` in `pyproject.toml` and can run in sequence,
  in parallel or as a DAG. Install: `uv add --dev poethepoet`, then `uv run poe <task>`, or
  `uv tool install poethepoet`. Cost: one dev dependency (it depends on pyyaml). [S20, S25]
- **just** 1.59.0 (2026-10-15): "a command runner, not a build system", which avoids "`make`'s
  complexity and idiosyncrasies" such as `.PHONY`. Separate binary: the README lists `uv tool
  install rust-just` / `pipx install rust-just` (PyPI `rust-just`), Homebrew, cargo and distro
  packages. just is not in the GitHub Ubuntu 24.04/26.04 runner image readmes, so CI needs an
  install step. [S21, S22]
- **make**: GNU Make is preinstalled on GitHub's Ubuntu runners (4.4.1 on the 26.04 image). On
  macOS, `/usr/bin/make` reports GNU Make 3.81 (observed 2026-12-18). Zero install cost for
  gcode's platforms. [S22, S23]
- **A plain script** (e.g. pi's `scripts/check.mjs`, hermes-agent's `scripts/check`) also costs
  nothing to install.

### What ruff, ty and typos say about hooks

- **ruff** (ruff-pre-commit README): hooks `ruff-check` (add `--fix`) and `ruff-format`. With
  `--fix`, put the lint hook before the formatter. "By default, the format hook also formats
  Python code blocks in Markdown files." There is a "Using Ruff with prek" section. The hook
  installs ruff from PyPI at the hook's `rev`, independent of `uv.lock`. [S18] (Not verified:
  whether `uv run ruff format --check` without arguments also checks Markdown.)
- **ty** (ty FAQ → `astral-sh/ty-pre-commit`, v1.5.0, 2026-12-17): the hook "runs uv's preview
  `uv check` command" and pins both ty and uv per rev. By default it "may … create or update a
  `uv.lock` file … and/or install or update dependencies into a local virtual environment"
  (`args: [--isolated]` avoids this). It never passes filenames, because a change in `a.py` can
  break `b.py`, and runs on every commit unless `always_run: false`. It has a prek section. [S19]
- **typos** (`docs/pre-commit.md`): `id: typos` "installs a prebuilt executable from GitHub
  releases" and by default writes fixes, which fails the commit when files change. A GitHub
  Action (`crate-ci/typos@v1.53.0`) exists. typos 1.53.0 is also on PyPI as `typos`, linked to
  crate-ci/typos, and mistral-vibe uses it as a dev dependency. [S27, S25]

### Commit-message linting outside pre-commit

- **conventional-pre-commit** v4.5.0 also works standalone: `pip install
  conventional-pre-commit`, then `conventional-pre-commit [types] input`, where `input` is the
  message file, e.g. `.git/COMMIT_MSG`. Any commit-msg hook could call it this way. [S28]
- **commitlint** v21.3.0 is a Node CLI (`npm install --save-dev @commitlint/cli`, Node ≥
  22.18.0). Its local-setup guide uses husky. [S29]
- **PR-title lint in CI**: amannn/action-semantic-pull-request (deepagents) and
  thehanimo/pr-title-checker (kimi-cli, kimi-code). With GitHub's default squash message, a
  single-commit PR keeps that commit's message, and a 2+-commit PR uses the PR title. [S24]

## 5. Options and trade-offs for gcode

Neutral; no recommendation.

**A. Hook tool**

| Option | What changes | For | Against |
|---|---|---|---|
| Keep pre-commit | nothing | Mature, most common in the Python refs; pre-commit.ci available for free | Maintainer declines uv integration; Python hook envs via virtualenv/pip unless pre-commit-uv is added; ruff `rev` vs `uv.lock` kept equal by hand |
| Switch to prek | `prek install` once; same YAML | Same config; uses uv; native fast path for gcode's 7 pre-commit-hooks; adopted by ruff, ty, CPython | 0.x with breaking changes in minor releases; no documented stability policy; newer (repo created 2024-10) |
| lefthook | rewrite config as `lefthook.yml` | Single binary, `uv add --dev lefthook` documented | Jobs run commands the project already provides; it does not build per-hook tool environments the way pre-commit/prek do, so typos, conventional-pre-commit and the hygiene checks would need another install path |
| Custom `.githooks` + `core.hooksPath` (octop, pi) | a shell script + one `git config` per clone | No tool | Hygiene hooks (whitespace, EOF, YAML/TOML, large files, branch guard) must be scripted or dropped; pre-commit can't coexist |
| No hooks (tau, nanobot, FreeHand…) | delete config | Nothing to install | Feedback only at CI time; commit-msg lint moves to PR titles or disappears |

**B. Installing a hook tool**

| Option | For | Against |
|---|---|---|
| `uv tool install` (now) | Not in the lockfile; one install per machine (kimi-cli, deepagents docs) | Version not pinned by the repo; hook bound to the tool env path |
| `uv add --dev` | Version locked in `uv.lock`; installed by `uv sync`, also in CI; pre-commit's own docs suggest requirements-dev (mistral-vibe, OpenHands, mini-swe-agent, aider, octop) | Adds a dev dependency (pre-commit brings 5; prek none); hook bound to one checkout's `.venv`, shared by all worktrees |
| `uvx tool@version` from a script/Makefile (deepagents) | Pinned without being a dependency | Version lives in a script, outside `uv.lock` |
| prek `--hook-command 'uv tool run prek'` | Hook not tied to one interpreter path | prek-only |

**C. The local "same as CI" command (#12)**

| Option | Seen in | For | Against |
|---|---|---|---|
| Makefile target | kimi-cli, deepagents, octop | Preinstalled on macOS and GitHub runners; hooks and CI can call the same target | Make's idiosyncrasies (e.g. `.PHONY`, per just's README); macOS ships the old 3.81 |
| Script file | pi, hermes-agent | No tool; full control over the output | Hand-rolled failure reporting |
| poethepoet | none of the refs | Tasks in `pyproject.toml`; `uv run poe check` | Extra dev dependency and syntax to learn |
| just | hermes-agent, codex, goose | Simple syntax | Not on GitHub's Ubuntu runner images; extra CI install step; fails #12's "nothing beyond uv" unless installed |
| pre-commit/prek as the runner | mistral-vibe, OpenHands SDK, aider | One list of checks for hooks and CI | ty, lint-imports and pytest need `repo: local` + `uv run` hooks; the tool must then be a dev dep (or uvx) to meet #12; whole-project checks don't fit per-file hooks (ty-pre-commit README) |
| uv-native | — | — | Does not exist for composite tasks; `uv check`/`uv format` are preview and cover only ty and ruff format |

Related choices: should the hooks call the #12 command (kimi-cli, octop, pi) or stay a fast
subset (deepseek-harness)? Should typos and the hygiene hooks also run in CI (today they don't)?
And should commit-message format be enforced on the PR title, since squash merges use it for
2+-commit PRs?

## 6. Sources

- [S1] pre-commit CHANGELOG — https://github.com/pre-commit/pre-commit/blob/main/CHANGELOG.md ; releases — https://github.com/pre-commit/pre-commit/releases
- [S2] pre-commit hook template and installer — https://github.com/pre-commit/pre-commit/blob/main/pre_commit/resources/hook-tmpl , https://github.com/pre-commit/pre-commit/blob/main/pre_commit/commands/install_uninstall.py
- [S3] pre-commit issues #3506 and #3222 — https://github.com/pre-commit/pre-commit/issues/3506 , https://github.com/pre-commit/pre-commit/issues/3222
- [S4] pre-commit docs — https://pre-commit.com/
- [S5] pre-commit/action README — https://github.com/pre-commit/action
- [S6] prek README and releases — https://github.com/j178/prek , https://github.com/j178/prek/releases
- [S7] prek compatibility, differences, quickstart — https://prek.j178.dev/compatibility/ , https://prek.j178.dev/diff/ , https://prek.j178.dev/quickstart/
- [S8] prek built-in hooks and language support — https://prek.j178.dev/built-in-hooks/ , https://prek.j178.dev/reference/built-in-hooks/ , https://prek.j178.dev/reference/language-support/
- [S9] prek changelog and CLI reference — https://github.com/j178/prek/blob/main/CHANGELOG.md , https://prek.j178.dev/reference/cli/ ; shim template https://github.com/j178/prek/blob/main/crates/prek/src/cli/install/mod.rs
- [S10] pre-commit-uv README — https://github.com/tox-dev/pre-commit-uv
- [S11] pre-commit.ci — https://pre-commit.ci/
- [S12] pre-commit.ci issues #13, #249 — https://github.com/pre-commit-ci/issues/issues/13 , https://github.com/pre-commit-ci/issues/issues/249
- [S13] lefthook README and Python install doc — https://github.com/evilmartians/lefthook , https://github.com/evilmartians/lefthook/blob/master/docs/installation/python.md
- [S13b] husky source and docs — https://github.com/typicode/husky/blob/main/index.js , https://github.com/typicode/husky/blob/main/docs/how-to.md
- [S14] uv issues #5903, #19918 — https://github.com/astral-sh/uv/issues/5903 , https://github.com/astral-sh/uv/issues/19918
- [S15] uv changelogs — https://github.com/astral-sh/uv/blob/main/CHANGELOG.md , https://github.com/astral-sh/uv/tree/main/changelogs
- [S16] uv CLI reference — https://docs.astral.sh/uv/reference/cli/
- [S16b] uv tools guide — https://docs.astral.sh/uv/guides/tools/
- [S17] uv preview features — https://docs.astral.sh/uv/concepts/preview/
- [S18] ruff-pre-commit README — https://github.com/astral-sh/ruff-pre-commit
- [S19] ty FAQ and ty-pre-commit README — https://github.com/astral-sh/ty/blob/main/docs/reference/typing-faq.md , https://github.com/astral-sh/ty-pre-commit
- [S20] poethepoet README and install docs — https://github.com/nat-n/poethepoet , https://poethepoet.natn.io/installation.html
- [S21] just README — https://github.com/casey/just
- [S22] GitHub runner images (Ubuntu 24.04 / 26.04) — https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md , https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2604-Readme.md
- [S23] `make --version` on macOS, observed locally on 2026-12-18
- [S24] GitHub docs, commit squashing — https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/configuring-commit-squashing-for-pull-requests
- [S25] PyPI JSON metadata (versions, `requires_dist`) for pre-commit, prek, poethepoet, rust-just, lefthook, conventional-pre-commit, typos — https://pypi.org/pypi/<name>/json
- [S26] gitrepository-layout (hooks and `$GIT_COMMON_DIR`) — https://git-scm.com/docs/gitrepository-layout
- [S27] typos pre-commit and GitHub Action docs — https://github.com/crate-ci/typos/blob/main/docs/pre-commit.md , https://github.com/crate-ci/typos/blob/main/docs/github-action.md
- [S28] conventional-pre-commit README — https://github.com/compilerla/conventional-pre-commit
- [S29] commitlint README — https://github.com/conventional-changelog/commitlint
