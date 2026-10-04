# AI Quant Phase 0A. `make check` is the local gate run before every push (no CI yet).
.PHONY: check lint format-check typecheck test fixtures acquire audit gate-a

check: lint format-check typecheck test

lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

typecheck:
	uv run mypy --strict src

test:
	uv run pytest -q

# The targets below are deliberate stubs: they exit 2 and never fake success.
fixtures:
	@echo "not implemented yet: WP3 (hand fixtures + reference simulator)"; exit 2

acquire:
	@echo "not implemented yet: WP4/WP5 (SimFin and public-benchmark acquisition)"; exit 2

audit:
	@echo "not implemented yet: WP4 (acquisition audit)"; exit 2

gate-a:
	@echo "not implemented yet: WP12/WP13 (reconciliation packet and Gate A record)"; exit 2
