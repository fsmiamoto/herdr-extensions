.DEFAULT_GOAL := check
.PHONY: setup check lint format typecheck test

setup:
	uv sync --frozen

# Check formatting without rewriting source files.
check: lint typecheck test
	uv run --frozen ruff format --check .

lint:
	uv run --frozen ruff check .

format:
	uv run --frozen ruff format .

typecheck:
	uv run --frozen mypy

test:
	uv run --frozen python -m unittest discover -s tests -v

.PHONY: prototype
prototype:
	HERDR_BIN_PATH="$$(command -v herdr)" python3 attention/prototype.py
