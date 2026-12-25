# 依次跑完所有检查，有一项失败就停下
.PHONY: check
check:
	uv run ruff format --check
	uv run ruff check
	uv run ty check
	uv run lint-imports
	uv run pytest
