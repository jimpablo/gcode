# Run every check in order and stop at the first failure
.PHONY: check
check:
	uv run ruff format --check
	uv run ruff check
	uv run ty check
	uv run lint-imports
	uv run pytest -n auto
