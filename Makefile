# `make check` runs the same checks as CI: CI calls `make lint` and
# `make test`, so the two cannot drift apart.

# These targets name tasks, not files: run them even if a file of the same
# name exists.
.PHONY: check lint test

# The first target is the default, so plain `make` runs this one.
# Make runs the prerequisites lint and test first, in order.
check: lint test

# Each recipe line runs in its own shell, and Make stops at the first line that
# fails, exiting non-zero.
# Run every hook on every file. no-commit-to-branch always fails on main, so
# skip it. A hook that fixes files fails too; the diff shows what it changed.
lint:
	SKIP=no-commit-to-branch uv run pre-commit run --all-files --show-diff-on-failure
	uv run ty check
	uv run lint-imports

# pyproject.toml deselects the tests marked `live`.
test:
	uv run pytest
