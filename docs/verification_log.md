# Orchestrator verification log

Each row records what the main session independently re-ran before accepting a work package.
"WIP checkpoint" commits are unverified snapshots saved because the container is ephemeral;
a row here is what makes their content verified.

| Date | WP | Verified at commit | What the orchestrator re-ran | Result |
|---|---|---|---|---|
| 2026-10-04 | WP0 + scaffold | ed63d34 | `make check`; read thresholds table | pass |
| 2026-10-04 | WP1 build | 1109b51 | ruff, mypy --strict, pytest tests/unit (230) | pass; harness + fixes pending |
| 2026-10-04 | WP3 fixtures | 443f7b8 | `sha256sum -c MANIFEST.sha256`; `verify_derivations.py` (15 files, 1725 derivations); hand re-check of fixture 02 (cash 499.5, equity 1049.5 → 1024.5 → 1099.5, return -50/2099) | pass |
| 2026-10-04 | WP2 | 9c9ce52, 55d4f14 | ruff, mypy, 225 tests; spot-checks 2024-07-03 close 17:00Z, 2024-03-11 close 20:00Z, next session after 2024-03-28 = 2024-04-01 | pass |
| 2026-10-04 | WP3 engines | a4d7e02 (content identical to working tree at verification) | fixture MANIFEST check; ruff; mypy; pytest tests/integration tests/unit/engine (195); `make fixtures` twice → OVERALL c1191d12efd3053aeb328cfd3b2f9080d173bc9ffbc60e5f2f8a855a59518f2a both runs; fixture 13 rejected DOUBLE_COUNTED_DIVIDEND | pass; review pending |
| 2026-10-04 | WP1 fixes (D1-D5, D14-D17) | a10ccbc (with earlier WIP 6f77e6a/c0f9b6c content) | ruff; mypy --strict src; pytest WP1 suites (1251 passed); probe of `validate_source_url` found `client_secret=` and `x-api-key=` accepted → sent back for widening | pass with follow-up |
| 2026-10-04 | WP3 v1.1 fixtures | 255c200 | verifier 18 files / 1842 derivations; MANIFEST check; diff of 09 shows labels-only change | pass |
| 2026-10-04 | WP5 build | 67db4d7 (content identical at verification) | 163 adapter tests; ruff; mypy; raw ZIP sha256 prefixes match manifest (french-c06d1c2e9a5e4f69, french-36756c5c25596485); raw rows `200810, 7.84` (Mom) and `200001, -4.74, 4.17, -1.10, -6.08, 4.48, 0.41` (5F) match parsed decimals; Mom 2000-01 recomputed from 6 VW portfolios ½(3.11-5.35)-½(-0.45-5.47)=1.84 = published | pass; review pending |
| 2026-10-04 | WP5 acquisition provenance attestation | 3880767 | The 29 benchmark snapshots record `adapter_commit=3880767f2241cc244b7419b0d81714b1f26f1c6b-dirty`. Orchestrator confirmed `git diff 3880767 HEAD -- src/aiquant/adapters` is empty at d82f786/b5067d7; the dirtiness came from unrelated engine/storage files. Manifests are immutable and are not edited. Independent review re-parsed 58,253 French cells (0 mismatches), OSAP 14,256 cells (0), JKP 13,367 rows (0); Mom = ½(SH+BH)−½(SL+BL) holds in all 1,196 months within one printed unit (0.01 pp) | attested |
| 2026-10-04 | WP5 fixes + hand rows | 252713d, 0b3339f | adapter+storage tests (944); real snapshot `french-68d90a218235b2c1`: both ragged EW return blocks raise `QuarantinedBlockError` by name and expose `field_1..field_8` only; hand-row test 28 passed, 0 skipped | pass |
| 2026-10-04 | WP3 fixes (v1.1, D18-D22) | f0ca53d (content identical at verification) | full `make check` → ruff, format, mypy --strict, 2134 passed; `make fixtures` → ALL PASS 18 files/1842 derivations, 13 REJECTED DOUBLE_COUNTED_DIVIDEND, 14/14b REJECTED TERMINATED_WITHOUT_EVENT, OVERALL 4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71 (pinned) | pass — Gate A1 engine evidence complete for fixtures; production ToleranceSpec (D20) still unresolved |
