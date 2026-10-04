# AI Quant Phase 0A. `make check` is the local gate run before every push (no CI yet).
.PHONY: check lint format-check typecheck test fixtures acquire acquire-benchmarks audit gate-a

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
# hand fixtures (stdlib + PyYAML, imports no project code); (2) manifest guard + both engines (and
# the decimal34 precision mode) against every fixture, the golden-hash pin, the prefix-invariance
# (no look-ahead) tests and the engine unit tests; (3) stable SHA-256 of the exact reference-engine
# output (each scenario is run twice in-process; run `make fixtures` again and the OVERALL line
# must not change; it exits non-zero if any fixture outcome differs from its own expected outcome).
fixtures:
	uv run python tests/fixtures/hand/wp3/verify_derivations.py
	uv run pytest -q tests/integration/test_wp3_*.py tests/unit/engine
	uv run python -m aiquant.engine.fixture_report

# WP5: frozen public benchmarks (French, OSAP, JKP) into data/raw (gitignored) with the registry
# at data/registry.sqlite. The identifying User-Agent must be supplied by the operator, e.g.
#   AIQUANT_USER_AGENT="aiquant-phase0a (research; contact: <you>)" make acquire-benchmarks
acquire-benchmarks:
	@test -n "$$AIQUANT_USER_AGENT" || { echo "set AIQUANT_USER_AGENT to an identifying string"; exit 2; }
	uv run python -m aiquant.adapters.acquire_benchmarks

# The targets below are deliberate stubs: they exit 2 and never fake success.
acquire:
	@echo "not implemented yet: WP4 (SimFin acquisition); public benchmarks: make acquire-benchmarks"; exit 2

audit:
	@echo "not implemented yet: WP4 (acquisition audit)"; exit 2

gate-a:
	@echo "not implemented yet: WP12/WP13 (reconciliation packet and Gate A record)"; exit 2
