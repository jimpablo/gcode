## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `jimpablo/gcode`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels, each named after its role. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Commits, PRs and issues

- Write all of them in short, plain English.
- Every PR Summary and every issue body starts with a Mermaid diagram of how the parts fit together. Give it a one-line caption on how to read it, and simple labels.
- Commit messages and PR titles: `type: summary`, e.g. `feat: add read tool`. Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`.
- PR bodies follow the `/pr` skill's template. When there is a ticket, the first line is `Closes #<ticket>`.
