# AI Quant Phase 0A/0B. `make check` is the local gate run before every push (no CI yet).
.PHONY: check lint format-check typecheck test oracles fixtures acquire acquire-benchmarks acquire-sec acquire-sec-submissions audit gate-a wp8-universe runner-counts runner-performance wp11-factors crypto-acquire crypto-audit crypto-baselines gate-b runner-account crypto-ledger search-spec c0b nulls c5-fit calibrate gate-c recon-packet ui console phase1-dry-run p2 phase1-record phase1-record-check paper paper-check

check: lint format-check typecheck oracles test

lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

typecheck:
	uv run mypy --strict src

# Independent hand-fixture oracles (stdlib + PyYAML, no project code): each re-derives every expected
# value of its fixtures. Not linted (D46); run here so a broken oracle fails the gate.
oracles:
	cd tests/fixtures/hand/wp7 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/wp9 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/wp10 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/wp8 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/runner && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/d79 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/runner_account && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/pb2 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/pb3 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/wp11 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/pb4 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/pb5 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/wp12 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c2 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c1 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c3 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c4 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c5 && sha256sum -c --quiet MANIFEST.sha256
	cd tests/fixtures/hand/c6 && sha256sum -c --quiet MANIFEST.sha256
	uv run python tests/fixtures/hand/wp3/verify_derivations.py
	cd tests/fixtures/hand/wp3_u23 && sha256sum -c --quiet MANIFEST.sha256
	uv run python tests/fixtures/hand/wp3_u23/verify_oracle.py
	uv run python tests/fixtures/hand/wp7/verify_oracle.py
	uv run python tests/fixtures/hand/wp9/verify_oracle.py
	uv run python tests/fixtures/hand/wp10/verify_oracle.py
	uv run python tests/fixtures/hand/wp8/verify_oracle.py
	uv run python tests/fixtures/hand/runner/verify_oracle.py
	uv run python tests/fixtures/hand/d79/verify_oracle.py
	uv run python tests/fixtures/hand/runner_account/verify_oracle.py
	uv run python tests/fixtures/hand/pb2/verify_oracle.py
	uv run python tests/fixtures/hand/pb3/verify_oracle.py
	uv run python tests/fixtures/hand/wp11/verify_oracle.py
	uv run python tests/fixtures/hand/pb4/verify_oracle.py
	uv run python tests/fixtures/hand/pb5/verify_oracle.py
	uv run python tests/fixtures/hand/wp12/verify_oracle.py
	uv run python tests/fixtures/hand/c2/verify_oracle.py
	uv run python tests/fixtures/hand/c1/verify_oracle.py
	uv run python tests/fixtures/hand/c3/verify_oracle.py
	uv run python tests/fixtures/hand/c4/verify_oracle.py
	uv run python tests/fixtures/hand/c5/verify_oracle.py
	uv run python tests/fixtures/hand/c6/verify_oracle.py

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

# WP6: bounded SEC EDGAR repair sample (one CIK, one concept, one fiscal period) into data/raw with
# the registry at data/registry.sqlite. Reads the SEC fair-access guidance first and keeps the rate
# below the maximum it states. The identifying User-Agent comes ONLY from the environment variable
# SEC_USER_AGENT (or, if unset, the SEC_USER_AGENT line of the gitignored .env, read in this recipe
# only; .env is not sourced because its value contains spaces). It is never printed or stored.
# Availability has no default: choose --availability filing-date (D9) or --availability acceptance
# (D50/D60: the D9 availability of the New York acceptance date; takes no further argument). Example:
#   make acquire-sec SEC_ARGS="--cik 0000320193 --tag StockholdersEquity --unit USD \
#     --period-end 2023-09-30 --decision-utc 2023-10-31T20:00:00Z --availability filing-date"
acquire-sec:
	@ua="$${SEC_USER_AGENT:-$$(sed -n 's/^SEC_USER_AGENT=//p' .env 2>/dev/null | sed -e 's/^"\(.*\)"$$/\1/')}"; \
	test -n "$$ua" || { echo "set SEC_USER_AGENT (environment or .env)"; exit 2; }; \
	SEC_USER_AGENT="$$ua" uv run python -m aiquant.adapters.sec_edgar $(SEC_ARGS)

# WP8 (D57): SEC submissions record (+ older-filings shards) of every CIK of a normalized company
# table, once, as immutable raw snapshots (resumable: CIKs already ok are never refetched). The
# User-Agent is extracted exactly as in `acquire-sec` (environment first, else the SEC_USER_AGENT line
# of the gitignored .env; never sourced, never printed or stored). Example:
#   make acquire-sec-submissions COMPANY_PARQUET=data/normalized/simfin_company/<version>/simfin_company.parquet \
#     SEC_SUBMISSIONS_ARGS=--allow-dirty
acquire-sec-submissions:
	@test -n "$(COMPANY_PARQUET)" || { echo "set COMPANY_PARQUET to a normalized simfin_company.parquet"; exit 2; }
	@ua="$${SEC_USER_AGENT:-$$(sed -n 's/^SEC_USER_AGENT=//p' .env 2>/dev/null | sed -e 's/^"\(.*\)"$$/\1/')}"; \
	test -n "$$ua" || { echo "set SEC_USER_AGENT (environment or .env)"; exit 2; }; \
	SEC_USER_AGENT="$$ua" uv run python -m aiquant.adapters.sec_submissions --company-parquet "$(COMPANY_PARQUET)" $(SEC_SUBMISSIONS_ARGS)

# WP8: month-end universe counts (counts only; no returns, no performance) into reports/wp8 (committed
# aggregates) and data/reports/wp8 (gitignored detail). Run it twice: the report hashes must not change.
wp8-universe:
	uv run python -m aiquant.audit.universe_counts $(WP8_ARGS)

# Runner phase 1 (real data): per-month counts and signal distributions of the newest common normalized
# release, NO return and NO performance ([G p.10]). Loads the FROZEN calibration spec (D66), resolves
# the exact release ids (D35), writes reports/runner/counts_and_distributions.{json,md} (committed
# aggregates; the header holds the release ids, the code commit, the spec SHA-256 and the open-case
# counts) and data/reports/runner/security_months.parquet (gitignored). Run it twice: the printed
# SHA-256 must not change. RUNNER_ARGS=--allow-dirty records '<sha>-dirty' for uncommitted code;
# RUNNER_ARGS="--version v1-..." pins a release.
runner-counts:
	uv run python -m aiquant.runs.counts_cli $(RUNNER_ARGS)

# Runner phase 2a (real data): the ACADEMIC gross close-to-close path of the same two fixed factors
# ([G p.8, 9]: r = (P_end + D)/P_start - 1, R_high - R_low, funded = half the spread) on the newest
# common normalized release. It runs phase 1 first (counts and distributions before any performance,
# [G p.10]) and then writes reports/runner/performance.{json,md} (committed aggregates: per-name
# holding returns, the three D55 recovery scenarios of a terminal exposure side by side with no
# headline value, the cumulative series, and the D79 (b) holding flags with the return kept; the
# header holds the release ids, the file digests, the code commit, the spec SHA-256/status, the
# decision dates and the counts). NO cost, borrow or account number is computed here (phase 2b).
# Run it twice: the printed SHA-256 must not change. RUNNER_ARGS=--allow-dirty records '<sha>-dirty';
# RUNNER_ARGS="--version v1-..." pins a release.
runner-performance:
	uv run python -m aiquant.runs.performance_cli $(RUNNER_ARGS)
# WP11 (stage 3): accounting factors (value / profitability / investment) on the exploratory panel.
# Reads the newest common normalized release, the FROZEN calibration spec (D66: refused otherwise,
# D97/U11-8 requires FROZEN_v2) and reports/wp8/universe_counts.json for the price-only context.
# Writes reports/wp11/accounting_factors.{json,md} (committed aggregates): per June decision the
# per-recipe counts, the exclusions by reason, the fraction excluded, the labelled publish-basis
# counterfactual, the Value = UNRESOLVED refusal line with the D97 wording and the two sealed
# [G p.11] result strings. NO return and NO performance number is computed ([G p.10]).
# Run it twice: the printed SHA-256 of the report files must not change. WP11_ARGS=--allow-dirty
# records '<sha>-dirty'; WP11_ARGS="--version v1-..." pins a release; WP11_ARGS="--years 2024,2025"
# pins the June decisions.
wp11-factors:
	uv run python -m aiquant.runs.wp11 $(WP11_ARGS)
# Runner phase 2b (real data): the equity ACCOUNT path. For each factor (momentum, lowvol) and each
# portfolio label the phase-1 factor code fixes (FUNDED_RESEARCH_PORTFOLIO, ECONOMIC_FACTOR_SPREAD)
# one continuous segmented WP3 account (D69, conventions C24-C28) is driven over every NYSE session
# from the first decision date to the data end: targets at the next session's open with the D49
# costs (10 bp per side at 1x/2x/3x), borrow on the actual short notional at 0.0025/252 per listed
# session and the three D76 recovery variants (1.0/0.7/0.0) side by side with NO headline. A U23/U26
# engine rejection is RECORDED (code, session, affected names), the affected month is `unavailable`
# and the run CONTINUES (D74, D77): a raise is an outcome, never a swallow. Writes
# reports/runner/account_performance.{json,md} (committed aggregates; the header holds the release
# ids and file digests, the FROZEN_v2 spec SHA-256 and the code commit) and
# data/reports/runner/account_daily.parquet (gitignored detail). Run it twice: the printed SHA-256
# must not change (determinism). ACCOUNT_ARGS=--allow-dirty records '<sha>-dirty' for uncommitted
# code; ACCOUNT_ARGS="--version v1-..." pins a release; ACCOUNT_ARGS="--starting-cash 1000000"
# sets the scale-only starting cash (not a frozen spec value).
runner-account:
	uv run python -m aiquant.runs.phase2b $(ACCOUNT_ARGS)

# WP4: SimFin FREE-tier acquisition into data/raw (gitignored) and the registry at
# data/registry.sqlite; writes reports/wp4/source_manifest.json and entitlement_audit.json.
# The key is read from the environment ONLY (never a command-line argument, which would show in
# `ps`); load it in the same shell command, e.g.
#   set -a; . ./.env; set +a; AIQUANT_USER_AGENT="aiquant-phase0a (research)" make acquire-simfin
# Uncommitted adapter code is refused unless ACQUIRE_ARGS=--allow-dirty (records '<sha>-dirty').
acquire-simfin:
	@test -n "$$SIMFIN_API_KEY" || { echo "set SIMFIN_API_KEY in the environment (not on the command line)"; exit 2; }
	@test -n "$$AIQUANT_USER_AGENT" || { echo "set AIQUANT_USER_AGENT to an identifying string"; exit 2; }
	uv run python -m aiquant.adapters.simfin $(ACQUIRE_ARGS)

# WP4: first acquisition audit of the exact snapshots named in reports/wp4/source_manifest.json.
# Detail goes to data/reports/wp4 (gitignored); the committed aggregates are
# reports/wp4/acquisition_audit.{json,md}. AUDIT_ARGS=--publish-releases [--allow-dirty] also
# publishes the normalized tables as WP1 releases. Run it twice: the report hashes must not change.
audit:
	uv run python -m aiquant.audit.acquisition_audit --manifest reports/wp4/source_manifest.json $(AUDIT_ARGS)

# Phase 0B stubs (plan_phase0b section 8): each becomes real in its work package, with a recipe
# documenting the exact command like `runner-counts`. They exit 2 and never fake success.
crypto-acquire:
	@echo "not implemented yet: PB1 (Binance USD-M acquisition: BTC/ETH slice first, archive enumeration, checksum-verified download, source-by-instrument matrix)"; exit 2

# PB2: the crypto instrument master and the frozen starter eligibility ledger (Gate B1). Reads the
# PB1 per-feed manifests (data/reports/pb1/<feed>/archive_manifest.json), the raw kline zips, the
# exchangeInfo payload and the FROZEN crypto spec; writes the committed aggregates
# reports/pb2/universe.{json,md} (+ the measured reports/pb2/universe_runtime.json) and the
# gitignored detail data/reports/pb2/membership_log.jsonl.gz. The exchangeInfo payload is required
# (metadata cannot be proven without it): pass CRYPTO_AUDIT_ARGS="--exchange-info <json>" or
# "... --exchange-info-snapshot <snapshot-id> --registry data/registry.sqlite". Run it twice: the
# printed SHA-256 of universe.json and universe.md must not change.
crypto-audit:
	uv run python -m aiquant.crypto.universe_audit $(CRYPTO_AUDIT_ARGS)

# PB3: the perpetual ledger engine (slow event reference + fast engine, [G p.17, 19]) replayed against
# the hand fixtures tests/fixtures/hand/pb3: manifest guard, both engines twice per program (a changed
# hash is nondeterminism), the PD13 v2 parity tolerance with the largest single-event residual and the
# difference decomposition printed per program, and one SHA-256 per program plus OVERALL.
# PB4: the PB4 fixture world (tests/fixtures/hand/pb4) replayed through the cost/risk/stress layer: the
# same manifest guard and frozen-spec refusal, then the report computed from the world's own
# observations and its SHA-256. Run it twice: both digests must not change.
# CRYPTO_LEDGER_ARGS="--program s1_long" replays a single pb3 program;
# CRYPTO_LEDGER_ARGS="--fixture-dir <dir>" points at another world of the same fixture shape;
# CRYPTO_LEDGER_PB4_ARGS="--fixture-dir <dir>" does the same for the pb4 family.
crypto-ledger:
	uv run python -m aiquant.crypto.ledger_cli --fixture pb3 $(CRYPTO_LEDGER_ARGS)
	uv run python -m aiquant.crypto.ledger_cli --fixture pb4 $(CRYPTO_LEDGER_PB4_ARGS)

# PB5: the three fixed crypto baselines (time-series trend, cross-sectional momentum, funding carry)
# plus the equal-weight venue return benchmark with lagged membership and the baseline report. Loads
# the FROZEN crypto spec (any other status refuses), the PB2 universe (the gitignored membership log
# written by `make crypto-audit`; R-1: the baselines rank and trade that universe), the PB1 archive
# (klines -> daily bars and the PD20 fill bars, fundingRate -> realized settlements, markPriceKlines
# -> the settlement marks, exchangeInfo -> the lot steps and minimum notional, spot_klines -> the
# carry legs' spot tape) and writes the committed aggregates reports/pb5/baselines.{json,md} plus the
# gitignored detail under data/reports/pb5. Prints the [G p.16] freeze manifest on every run
# (carrying the source digest); --freeze also writes reports/pb5/baseline_freeze.json and refuses a
# dirty tree. Run it twice: the printed baselines.json and baselines.md SHA-256 values must not
# change.
#   CRYPTO_BASELINES_ARGS="--klines-manifest <path> --exchange-info <json> --funding-manifest <path>
#   --mark-manifest <path> --spot-exchange-info <spot json>" (all required for real data: the PB5
#   report is never produced from a partial archive, and a carry arm whose spot leg is unsourced
#   refuses; also --raw-root/--membership-log/--out-dir)
#   CRYPTO_BASELINES_ARGS="--fixture pb5" replays the hand fixtures (inputs only) instead
crypto-baselines:
	uv run python -m aiquant.crypto.baselines_cli $(CRYPTO_BASELINES_ARGS)

# PB6: the Gate B record (Phase 0B crypto mechanics, [G p.2, 15, 19, 34, 36]). Reads the COMMITTED
# artifacts, each digest-checked against the pin the verifier accepted (the PB1 source-by-instrument
# matrix a961e63b..., the PB2 audit pair ea417ba8.../b1d9eca2... per D116, the D131 account pair
# 8b7eed17..., and the PB5 baselines pair + freeze, whose pins are filled here once the controller
# records the accepted two-run pair) so a moved byte refuses instead of rebasing; re-runs the four
# committed, manifest-locked crypto oracles plus the two ledger replays (the slow reference against
# the fast engine over the pb3 programs, and the pb4 PD13 v2 tolerance application), recording what
# each produced (count, pins, stdout digest) and parsing the replays' published residuals, applied
# tolerances and difference decompositions so the record traces the [G p.19] agreement to measured
# numbers; parses the exceptions register and the PB6 traceability rows live; validates the record
# against reports/gate_b/record_schema.json; writes reports/gate_b/gate_b.{json,md} (committed
# aggregates) and prints both SHA-256. Until the frozen baselines exist this target REFUSES cleanly
# and names them - it never fabricates a record. The record is NOT signed: every signature row
# carries CONTROLLER-SIGNOFF-REQUIRED with a null name and date ([G p.34], D4/D134), and every open
# exception is on page one and in the appendix. Run it twice: the two printed SHA-256 must not
# change (determinism).
# GATE_B_ARGS=--allow-dirty records '<sha>-dirty' for uncommitted code.
gate-b:
	uv run python -m aiquant.gates.gate_b $(GATE_B_ARGS)

# Phase 0C (plan_phase0c section 8). `search-spec` is real from C0a (C0 owns the spec): it
# validates specs/search_spec.yaml with the aiquant.search.spec loader and prints the canonical
# SHA-256, the status and the parameter/unresolved counts. A DRAFT_v1 file prints normally; the
# campaign refusal lives in the loader and in the `--require-frozen` mode, which the later
# `make calibrate` (C6) uses. Run it twice: the printed hash must not change.
search-spec:
	uv run python -m aiquant.search.spec_cli --spec specs/search_spec.yaml

# C0b (plan_phase0c C0; PD30, PD39, PD46; specs/c0b_design.md): the MEASURED partition lock and
# MERNE, the drawn certification seed manifest and the spec freeze. `--phase measure` (the
# default) is READ-ONLY: it measures the lock from the committed PB1 source-by-instrument matrix
# (reports/pb1/source_by_instrument.json), MERNE from the frozen PB5 baselines
# (reports/pb5/baselines.json + baseline_freeze.json, the discovery-region drag, never a
# full-sample figure) and the certification manifest (requires --manifest-id/--manifest-frozen-at:
# C6-R13 has no default identity), prints a summary (--json for the full mapping) and EXITS 2
# while a block is unavailable, naming it - an incomplete C0b is never a fake success.
# `--phase write` writes reports/gate_c/c0b/ artifacts only from a complete measurement;
# `--phase freeze` additionally applies the enumerated leaf fills to specs/search_spec.yaml
# (byte-preserving: no comment, blank line or other leaf moves), writes it atomically and then
# re-loads it, requiring FROZEN_v1 and C6's frozen-manifest identity round trip. Phase 1 of C0b
# (before the PB5 freeze) runs `measure` only: no real spec or artifact is written.
# Run it twice: every printed digest and the artifacts must not change. Examples:
#   C0B_ARGS="--phase measure --json"
#   C0B_ARGS="--phase freeze --manifest-id <id> --manifest-frozen-at <instant>"
c0b:
	uv run python -m aiquant.search.c0b_cli $(C0B_ARGS)

# The 0C targets below: `nulls` became real in C5 (its recipe documents the command); `calibrate`
# and `gate-c` remain deliberate stubs (the acquire/gate-a pattern): they print what will implement
# them, exit 2 and never fake success. Each becomes real in its work package.
# C5 (real from this WP): generate the eight null worlds of [G p.24] plus the funding/friction
# cases, print every world's manifest and tables hash, the zero-edge coherence gates, BOTH shuffle
# enumerations (the published single-row family: 26,880 arrangements, 0 undetected alternatives;
# the two-row family: 270,950,400 arrangements, 174 passing, 168 undetected alternatives -- outside
# the single-row tolerance and published as such, specs/c5_design.md 5.3), the pre-campaign gate of
# every world (coherent, enumerated, detected; a failed gate refuses with exit 1), the
# PD45 moment-fit report (measured null + reason until C0b), the seven structural-trap outcomes
# ([G p.24]: future-row, delayed-forecast, negative shift, centered window, full-sample scaler,
# holdout path read, the execution-delay sensitivity) and the S28 runtime counts. It reads only the
# frozen documents (specs/search_spec.yaml) and the c3 fixture directory the accounting replay
# consumes; it writes nothing. Run it twice: every printed digest must not change (determinism).
# NULLS_ARGS="--plant-shift <fraction>" sets the illustrative W-PE plant scale of the smoke run
# (the project value is C0b's measured MERNE, PD46).
nulls:
	uv run python -m aiquant.nulls.cli $(NULLS_ARGS)

# C5 REAL FIT (PD45; specs/c5_fit_design.md): the measured discovery-region panel and the fitted
# generator vector. `--phase fit` (the default) is READ-ONLY: it reads the PB2 gate's own ledger
# (data/reports/pb2/membership_log.jsonl.gz), the PB5 klines release manifest
# (data/reports/pb5/inputs/klines_manifest.json) and the raw monthly archives under data/raw
# (every archive re-hashed against its manifest digest before it is parsed), measures the nine PD45
# moments on the locked discovery region (data/ is read-only; no campaign and no campaign result is
# ever read), fits the declared zero-edge construction's parameters, prints the ten rows
# (measured / fitted / tolerance / within) and WRITES NOTHING. `--phase write` writes
# reports/gate_c/c5_fit/fit_report.json|.md (atomic, byte-identical on a re-run); `--phase freeze`
# additionally flips specs/search_spec.yaml to FROZEN_v4 (the enumerated leaf fills + the D141
# header refresh, staged/validated/committed) and prints the before/after canonical hashes. The
# default input paths point at the repository of record; `--repo-root` names it and every recorded
# path is repo-relative (never absolute). Run it twice: every printed digest must not change.
#   C5_FIT_ARGS="--phase fit"
#   C5_FIT_ARGS="--phase write"
#   C5_FIT_ARGS="--phase freeze --repo-root /path/to/the/repository/of/record"
c5-fit:
	uv run python -m aiquant.nulls.real_fit_cli $(C5_FIT_ARGS)

# C6: the campaign runner's phases. `--phase calibration|certification|power` runs one phase over
# the C5 worlds and prints the per-design bound, the calibration margin (C6-A1), the power cells
# (PD50/C6-A2), the ACTUAL execution mode/workers used (a registry forces the serial path: it is
# reported as serial with its reason, never as the requested worker count) and the [G p.33] runtime
# estimate; `--records-out` writes the per-campaign records. Each certification/calibration campaign
# draws its OWN world realization from its frozen seed (C6-R12) and the pre-campaign gate of
# specs/c5_design.md 5.3 runs while its site is built (a refused world never starts a campaign).
# The FROZEN mode is the default and requires FROZEN_v1, the locked partition (C0b), the C6-A3 seed
# draw procedure, the frozen manifest identity (seeds.certification_manifest_{id,frozen_at,sha256},
# C6-R13) and the measured MERNE: today's spec is DRAFT_v1, so the real command REFUSES with
# SPEC_NOT_FROZEN - which is correct and is tested (tests/unit/campaigns/test_c6_cli.py). The
# fixture mode (--fixture-scale, the D46 pattern) runs the same code on the fixture worlds with
# DECLARED counts into --out-dir (never reports/gate_c/); it still requires a FROZEN_v1 document,
# and --worlds/--manifest-id/--frozen-at are its declared shape/identity overrides (printed and
# recorded, never a silent replacement of the spec's pin).
# Run it twice: the printed records_sha256 must not change. Examples:
#   CALIBRATE_ARGS="--phase certification --workers 2"
#   CALIBRATE_ARGS="--fixture-scale --spec <frozen fixture spec> --worlds zero_edge \
#     --campaigns-per-design 2 --power-runs-per-cell 2 --out-dir data/reports/campaigns"
calibrate:
	uv run python -m aiquant.campaigns.cli --command calibrate $(CALIBRATE_ARGS)

# C6: the Gate C record ([G p.34] C1/C2 rows; reports/gate_c/README.md). It runs the calibration,
# the certification and the power phases, computes the bound PER DESIGN (pooled reported only),
# carries every open exception of docs/exceptions.md on page one and in the appendix, writes
# gate_c.json / manifest.json / gate_c.md / evidence/S1..S33.json and validates the record against
# reports/gate_c/record_schema.json. The record is written UNSIGNED (G13-4: the
# CONTROLLER-SIGNOFF-REQUIRED marker with a null name and date). A bit-identical regeneration is
# NOT the acceptance: content_assertions_passed must be true. Run it twice: the artefacts must be
# byte-identical. The real mode writes into reports/gate_c/; the fixture mode (--fixture-scale)
# writes into --out-dir (default data/reports/gate_c_fixture) and validates against a DERIVED schema
# whose two count constants are the declared fixture counts (printed and recorded in manifest.json):
# a fixture-scale run is not the [G p.25] certification.
gate-c:
	uv run python -m aiquant.campaigns.cli --command gate-c $(GATE_C_ARGS)

# P1 (docs/phase1_llm_proposer.md): the Phase-1 LLM proposer/critic DRY RUN. One propose -> critique
# cycle on the FIXTURE-SCALE null world with the in-process fake provider: no campaign, no real
# crypto data, no live call, no API key ([G p.32]: no real discovery performance is viewed). It
# reads the spec through the campaign-path freeze gate, so SPEC must name a FROZEN spec file - the
# repo's own specs/search_spec.yaml is DRAFT_v1 and is refused, exactly as a campaign refuses it
# (the C6 tests' `frozen_spec_file` builder writes one). A live provider is opt-in and manual:
#   uv run python -m aiquant.search.proposer.cli --dry-run --provider deepseek \
#     --allow-live-call --spec <a FROZEN search spec>
phase1-dry-run:
	uv run python -m aiquant.search.proposer.cli --dry-run --provider fake --spec "$(SPEC)"

# P2 (docs/plan_phase1.md P2; specs/p2_design.md): the bounded discovery campaign on the REAL panel.
# `--mode plan` (the default) prints the frozen leaves, the declared source paths, the M2 table map,
# the D148 frozen-benchmark block and the open escalations, and reads no data. `--mode dry-run`
# builds a SYNTHETIC real-shaped panel under a temporary directory and runs one fixture-scale
# campaign with the in-process fake provider: no data/ read, no registry write, no live call.
# `--mode campaign` is the ONE real campaign: it needs its declarations (--seed, --expected-block,
# --world-id, --design). The two boundaries this comment used to name are CLOSED: E-P2-1 (the real
# world row W-RD / design real_panel now exists in nulls/manifest.py, runnable and never pooled)
# and E-P2-3 (the frozen runner takes the declared-baseline parameter; D148/C6-R8 binds Phase 1 to
# the frozen PB5 benchmark artefact). A live provider is opt-in and manual:
#   uv run python -m aiquant.phase1.cli --mode campaign --provider openai --allow-live-call \
#     --campaign-id P1-REAL-<n> --seed 20261016 --expected-block phase1 --world-id W-RD \
#     --design real_panel --rounds 6 --reuse-prior-evaluations
# `--reuse-prior-evaluations` (default off) declares the registry's prior evaluations as this
# campaign's memory: a compiled specification a prior campaign evaluated at identical inputs is
# recorded as a duplicate reusing that trial, never re-walked (specs/p2_design.md section 15).
# `--rounds` (default 1) is how many proposal rounds the campaign may run (E-P2-9, specs/p2_design.md
# section 14): the campaign's shape is a declaration like --seed, the loop stops on its own rules
# (the fixed budget, a family whose variants all failed the screens, two consecutive empty rounds),
# and the record's `rounds` block names the rounds that ran and the rule that stopped the campaign.
# The hypothesis ceiling is hard (section 16.1): a round admits at most the remaining
# `search.hypotheses_max` proposals and the refused tail is recorded.
p2:
	uv run python -m aiquant.phase1.cli $(P2_ARGS)

# P6/P3 (docs/plan_phase1.md; specs/phase1_record_design.md): the Phase-1 record and the shortlist
# freeze. `make phase1-record` reads the campaign records under data/reports/phase1/ and the
# registry READ-ONLY (sqlite mode=ro + query_only) and writes reports/phase1/{phase1_record.json,
# phase1_record.md,shortlist_freeze.json,manifest.json}; `make phase1-record-check` regenerates every
# byte in memory and compares it with the committed files (determinism). No timestamp, no generating
# commit, no absolute path and no random value reaches an artifact. The record carries the measured
# null verdict, the PD36 accounting, the primary-test evidence, D168's bound scope, the never-used
# holdout seal, the runtime/cost sums, the two pinned data versions and P1-REAL-0021's exhaustion
# row. When data/ lives outside the checkout (a linked worktree), pass it explicitly:
#   PHASE1_RECORD_ARGS="--data-root /path/to/AIQuant/data"
phase1-record:
	uv run python -m aiquant.phase1.record_cli --command record $(PHASE1_RECORD_ARGS)

phase1-record-check:
	uv run python -m aiquant.phase1.record_cli --command check $(PHASE1_RECORD_ARGS)

# Paper trading and the PNL record (PD62; specs/paper_trading_design.md). `make paper` replays the
# frozen PB5 baseline rule set (the four [G p.16] books plus the [G p.16] comparators: BTC
# buy-and-hold and cash) over the validation window 2024-01-01..2025-03-31, day by day through the
# crypto ledger engine, on the complete tape (read-only), and writes
# reports/paper/{paper_run.json,paper_run.md,manifest.json} plus the gitignored detail
# data/reports/paper/paper_detail.jsonl.gz (the committed record carries its digest). The shortlist
# is empty, so the record states that the run demonstrates the harness over the declared baselines
# and is NOT evidence for the discovery. `paper-check` regenerates every byte in memory and
# compares; it uses the committed record's declared code commit and refuses when the paper sources'
# digest differs.
#   PAPER_ARGS="--allow-dirty" records '<sha>-dirty' for uncommitted paper/ledger/baseline code.
#   The tape is gitignored and lives under --data-root (default <repo>/data); in a linked worktree
#   pass the main checkout's data directory explicitly:
#     PAPER_ARGS="--allow-dirty --data-root /path/to/AIQuant/data" make paper
#     PAPER_ARGS="--data-root /path/to/AIQuant/data" make paper-check
paper:
	uv run python -m aiquant.phase1.paper_cli --command record $(PAPER_ARGS)

paper-check:
	uv run python -m aiquant.phase1.paper_cli --command check $(PAPER_ARGS)
# WP12 (Gate A3): the equity reconciliation packet. Reads the COMMITTED runner reports
# (reports/runner/performance.json, reports/runner/account_performance.json), the WP11
# accounting-factor report for the definition table's LIMITED/E3 diagnostic rows, and the FROZEN
# calibration spec (D66: refused otherwise); writes reports/wp12/packet.{json,md} (committed
# aggregates) and prints their SHA-256. The packet is the reconciliation report, NOT an alpha claim
# [G p.12]: it presents the two [G p.9] portfolio conventions labelled separately, the three D55
# recovery scenarios side by side with no headline selection (U-R8, D117 (b)), the common-date
# alignment with every skipped month recorded and never filled (U21, D117 (a)), and the fixed-order
# attribution of the largest result-driven outliers ([G p.12]). The comparison members are
# PRESENCE-CONDITIONAL: a factor whose frozen benchmark snapshot WP5 acquired into the gitignored
# data/raw/{french,jkp} computes every computable member through the fixture-pinned recon.compare
# functions (per D55 recovery track and labelled convention); an absent snapshot REFUSES the member
# with the searched path, a present-but-unreadable one refuses BENCHMARK_READ_FAILED with the error,
# and nothing is ever fabricated (D118, specs/wp12_design.md section 9.1). The per-name detail (the
# constituent overlap) stays refused: the committed reports publish no held-name sets. Run it
# twice: the two printed SHA-256 must not change (determinism).
# RECON_ARGS=--allow-dirty records '<sha>-dirty' for uncommitted code;
# RECON_ARGS="--review-count 5" publishes a shorter attributed outlier list.
recon-packet:
	uv run python -m aiquant.recon.packet $(RECON_ARGS)

# WP13: the Gate A record (Phase 0A closure, [G p.2, 12, 34]). Reads the COMMITTED artifacts, each
# digest-checked against the pin the verifier accepted (the WP12 packet 5e9dc279..., the runner
# performance pair 6540eaee..., the D131 account pair 8b7eed17..., the WP11 and WP8 reports, the WP4
# audit) so a moved byte refuses instead of rebasing; re-runs the 12 committed, manifest-locked
# oracles of the evidence rows and records what they produced (count, pins, stdout digest); parses
# the exceptions register and the WP13 traceability rows live; validates the record against
# reports/gate_a/record_schema.json; writes reports/gate_a/gate_a.{json,md} (committed aggregates,
# about 35 s since it runs the oracles) and prints both SHA-256. The packet is an INPUT here and is
# never regenerated: `make recon-packet` needs the gitignored data/raw benchmarks and would overwrite
# a frozen artifact. The record is NOT signed - every signature row carries CONTROLLER-SIGNOFF-
# REQUIRED with a null name and date ([G p.34], D4) - and every open exception is on page one and in
# the appendix. Run it twice: the two printed SHA-256 must not change (determinism).
# GATE_A_ARGS=--allow-dirty records '<sha>-dirty' for uncommitted code.
gate-a:
	uv run python -m aiquant.gates.gate_a $(GATE_A_ARGS)

# UI v1 (docs/ui.md): the read-only dashboard over the committed artifacts. Installs the
# pinned npm dependencies and type-checks + builds the static bundle into ui/dist/. It reads
# the repository and writes nothing outside ui/ (node_modules and dist are gitignored).
# This target only builds. To look at it: `cd ui && npm run dev` (http://127.0.0.1:5173);
# to run the vitest suite: `cd ui && npm test`; to refresh the digest index after artifacts
# have appeared or changed: `cd ui && npm run index`. The artifact server is read-only and
# binds to 127.0.0.1 by default because it serves the repository's reports/ and data/reports/.
ui:
	cd ui && npm install
	cd ui && npm run build

# The admin console v2: the same bundle plus the read-only data layer (Activity, Trials,
# Findings, Campaigns) served by one stdlib-only Node service on 127.0.0.1. GET and HEAD
# only; it never executes a shell, never writes to the repository, and opens the registry
# with mode=ro on a copy in its own temporary directory. Point it at another checkout with
#   make console CONSOLE_ARGS="--repo-root /path/to/checkout --port 5174"
# and see ui/scripts/console-cli.mjs --help for the rest.
console:
	cd ui && npm install
	cd ui && npm run build
	cd ui && npm run console -- $(CONSOLE_ARGS)

# The targets below are deliberate stubs: they exit 2 and never fake success.
acquire:
	@echo "not implemented yet; SimFin: make acquire-simfin; public benchmarks: make acquire-benchmarks"; exit 2
