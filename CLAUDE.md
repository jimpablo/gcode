## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `jimpablo/gcode`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels, each named after its role. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Writing

- Write commits, PRs, issues, the README and code comments in short, plain English.
- Commit messages and PR titles follow Conventional Commits, e.g. `feat: add read tool`.
- PR bodies follow the `/pr` skill's template. When there is a ticket, the first line is `Closes #<ticket>`.
- When a PR or issue adds or changes how parts fit together, start it (in a PR, the Summary) with a Mermaid diagram that has a one-line caption and simple labels. Small tasks can go without one.
