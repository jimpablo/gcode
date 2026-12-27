# Run every check in order and stop at the first failure
.PHONY: check
check:
	uv run ruff format --check
	uv run ruff check
	uv run ty check
	uv run lint-imports
	uv run pytest -n auto

# PROTOTYPE: try the first TUI. "tui" uses a scripted model, "tui-real" a real one.
.PHONY: tui tui-real
tui:
	@uv run python -m gcode.coding_agent.prototype_tui
tui-real:
	@uv run python -m gcode.coding_agent.prototype_tui --real
