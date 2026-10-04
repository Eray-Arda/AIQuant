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

# WP3 (Gate A1): one command rebuilds the fixture evidence. (1) independent derivation check of the
# hand fixtures (stdlib + PyYAML, imports no project code); (2) manifest guard + both engines against
# every fixture + engine unit tests; (3) stable SHA-256 of the exact reference-engine output (each
# scenario is run twice in-process; run `make fixtures` again and the OVERALL line must not change).
fixtures:
	uv run python tests/fixtures/hand/wp3/verify_derivations.py
	uv run pytest -q tests/integration/test_wp3_fixtures.py tests/unit/engine
	uv run python -m aiquant.engine.fixture_report

# The targets below are deliberate stubs: they exit 2 and never fake success.
acquire:
	@echo "not implemented yet: WP4/WP5 (SimFin and public-benchmark acquisition)"; exit 2

audit:
	@echo "not implemented yet: WP4 (acquisition audit)"; exit 2

gate-a:
	@echo "not implemented yet: WP12/WP13 (reconciliation packet and Gate A record)"; exit 2
