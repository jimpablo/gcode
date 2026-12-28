# Run every check in order and stop at the first failure
.PHONY: check
check:
	uv run ruff format --check
	uv run ruff check
	uv run ty check
	uv run lint-imports
	uv run pytest -n auto

# Run the test files that this branch changes ten times, to find tests that pass by luck
.PHONY: repeat
repeat:
	files=$$(git diff --name-only --diff-filter=d --merge-base origin/main -- 'tests/test_*.py'); \
	test -z "$$files" || uv run pytest -n auto --count 10 $$files
