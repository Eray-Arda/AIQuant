# PB0 design — protocol and specs for Phase 0B

Status: PB0 design, 2026-10-11. Authority: `docs/plan_phase0b.md` (frozen, D82–D88), which is itself
subordinate to [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (v1.0,
4 Oct 2026, 39 pp.; page numbers are PDF pages). This document records scope, [G] references, data
contracts, invariants, failure modes and how each plan acceptance test is satisfied. The frontend
perspective of the fullstack-guardian workflow is N/A (no UI in PB0); the security checklist is
applied to the one input surface PB0 creates (a YAML file read from disk).

## 1. Scope

PB0 writes the Phase 0B protocol: the 0B charter, `specs/crypto_spec.yaml` v1 (status `DRAFT_v1`),
the DRAFT/frozen spec loader, the traceability/threshold/exceptions/licence registers and the
Makefile stubs. It writes **no** acquisition code, no universe code, no ledger and no baseline.
It does not touch `src/aiquant/adapters/` or `tests/fixtures/hand/` (PB1 and the fixture author own
those). It does not modify `specs/calibration_spec.yaml` ([G p.9]; plan section 5: independent
version numbering).

Assigned work items and their acceptance tests, as listed in the plan's PB0 section:

1. `docs/charter_phase0b.md` — scope 0B only.
2. `specs/crypto_spec.yaml` v1 — every later-PB parameter present with a [G] page or the frozen
   default label.
3. The loader and its unit tests (plan PB0 format detail: canonical-JSON SHA-256 stored in every
   run; a loader that refuses any status other than its own `FROZEN_v1` for real-data runs).
4. `docs/traceability.md` — 0B T-rows from T75, H-rows from H36, the C4 row updated.
5. `docs/exceptions.md` — E4 and E5 in the [G p.34] narrow form.
6. `docs/data_license_register.md` — Binance and Kraken rows before acquisition (plan ground rule 11).
7. `Makefile` — deliberate stubs for `crypto-acquire`, `crypto-audit`, `crypto-baselines`, `gate-b`.

## 2. [G] page references used

| [G] page | Provision used by PB0 |
|---|---|
| 2 | 0B question and required product; signed gate record; "insufficient independent evidence must not be converted into a positive result by relaxing a threshold"; the same person may fill every role |
| 3 | Evidence-label rule (quoted box); cash-and-carry is not a guaranteed funding yield (C4); freeze defaults before viewing candidate results |
| 6 | Bar-count/memory estimates (referenced by the plan's sizing discipline) |
| 7 | Shared table contracts; UTC timestamps with explicit units; decimals or checked precision for the final ledger; missing-data reason codes `pre_listing, no_trade, outage, late_publication, schema_error, terminated, unknown`; a checksum authenticates bytes, not economic correctness |
| 13–15 | Crypto acquisition, historical universe, eligibility ledger, gap classification, benchmark comparability (the B1 evidence) |
| 16–17 | The three fixed baselines; event ordering and the perpetual ledger; accounting, rebalance sizing, fill lifecycle (the B2 evidence) |
| 18–19 | Cost model, capacity, risk constraints, stress fixtures, engine agreement and the parity tolerance |
| 33 | Days 1–2 pattern (charter/spec/licence register/preliminary split policy) and Days 7–8/9–10 crypto tasks; "never skip point-in-time or ledger tests to preserve an arbitrary calendar milestone" |
| 34 | Gate ledger rows B1/B2 with "decision if missing"; exceptions must be narrow; who signs what |
| 35 | Crypto block of the starter manifest (the [G] numbers PB0 must carry verbatim); dataset dates and the eligible sample are filled from the acquisition audit before preregistration |
| 37 | Vendor facts describe a check, not a guarantee |

## 3. Data contracts

### 3.1 `specs/crypto_spec.yaml` (the file PB0 freezes the format of)

Tree of mappings; leaves are parameter nodes `{value, source[, note]}` or unresolved nodes
`{unresolved: true, source, note}`. Exactly the rules of `specs/calibration_spec.yaml`
(`src/aiquant/equity/calibration.py`), with two deltas:

* a `source` may cite `[G p.N]`, `PDn` (the plan's frozen-default IDs), `Dn` or `En`;
* the PD citation string used throughout is
  `PDn (frozen by the controller 2026-10-11, user review pending; docs/plan_phase0b.md section 5)`.

Non-integer numbers are quoted decimal strings; a YAML float is rejected so every value stays exact
(plan PB0 format detail). Required sections, enforced by the loader and listed in section 4 below:
`metadata, venue, acquisition, bars, decision, eligibility, accounting, costs, capacity, risk,
baselines, comparators, report, labels, tolerance, gates, missing_data, dates, unresolved`.

Canonical hash: SHA-256 of `json.dumps(tree, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`.
It changes if and only if a key, value, source or note changes — not with comments, key order, quoting
style or line endings.

### 3.2 `src/aiquant/crypto/spec.py` (API)

```text
DEFAULT_SPEC_PATH: Final = Path("specs/crypto_spec.yaml")
FROZEN_STATUS: Final = "FROZEN_v1"

class CryptoSpecError(ValueError): ...            # format violation (message names the path)
class CryptoSpecNotFrozenError(CryptoSpecError): ...  # real-data run on a non-frozen spec

def canonical_json(tree: Mapping[str, Any]) -> str: ...
def spec_hash(tree: Mapping[str, Any]) -> str: ...
def parse_crypto_spec(text: str) -> CryptoSpec: ...   # validate + hash
def load_crypto_spec(path=DEFAULT_SPEC_PATH) -> CryptoSpec: ...          # draft allowed
def require_frozen(spec: CryptoSpec) -> CryptoSpec: ...
def load_frozen_crypto_spec(path=DEFAULT_SPEC_PATH) -> CryptoSpec: ...   # entry of real-data runs
def iter_parameters(tree) -> Iterator[tuple[str, Mapping[str, Any]]]: ...

@dataclass(frozen=True)
class CryptoSpec:
    tree: Mapping[str, Any]
    sha256: str
    def value(self, dotted_path: str) -> Any: ...  # KeyError: unknown path / unresolved node
```

Typed, `mypy --strict` clean, no I/O beyond reading the file, no global state.

### 3.3 Registers (document contracts)

* `docs/traceability.md` section 4: one row per [G] provision used by 0B with planned module and
  planned test location, status `planned`; H-rows in section 3.1 for every crypto number.
* `docs/exceptions.md`: E4/E5 use the register's existing columns; gate = B1/B2.
* `docs/data_license_register.md`: one row per source, `verified_on` = the date the terms were
  actually read.

## 4. Invariants

1. **Every number is cited.** Every leaf of the crypto spec has a `source` matching
   `[G p.N] | PDn | Dn | En`; the tests assert this over the whole tree, and nothing in PB0's own
   documents introduces a number absent from [G] or PD1–PD29 (or, where the frozen plan states a
   reporting convention, from the plan itself with the plan named as the source).
2. **[G] values are verbatim.** The [G p.35] crypto manifest values appear byte-identical to the
   guide: `binance_usdm_linear`, `1h`, `daily_00_UTC`, `50`, `90`, `30`, `10000000`, `1.0`, `0.10`,
   `0.001`. The tests pin them.
3. **Unresolved carries no value.** The dates and cutoffs that [G p.35] says must come from the
   acquisition audit are `{unresolved: true, ...}`; the concrete stablecoin/leveraged-token lists
   (PD7) are unresolved because PB2 finalises them with evidence.
4. **Draft cannot run.** `metadata.status` is `DRAFT_v1`; any real-data pipeline must call
   `load_frozen_crypto_spec`, which raises `CryptoSpecNotFrozenError` until the spec is `FROZEN_v1`
   after PB1's coverage audit ([G p.3, 16, 35]).
5. **The hash is the identity.** The same tree always hashes to the same hex digest; a value change
   changes it. Runs record the path, status and hash (plan PB0 format detail).
6. **Registers are append-only.** Existing rows are never rewritten; the C4 row is *extended* in its
   "Applies to 0A?" cell (the row records applicability, not a result). E-rows and H-rows are only
   added.
7. **No fabrication of licence terms.** A licence row states only what was read at a named URL on the
   checked date; anything unreadable is recorded as "not retrievable / not stated" plus the register's
   "to be verified at acquisition" rule.

## 5. Failure modes and mitigations

| Failure mode | Mitigation in PB0 |
|---|---|
| A later WP needs a parameter that was never frozen → an agent invents a value | The spec carries every plan section-5 value and every [G p.35] value, including the ones later PBs consume; unresolved ones are visible, not silently defaulted |
| A draft spec silently feeds a real-data run | `load_frozen_crypto_spec` + `CryptoSpecNotFrozenError` (tested with the real DRAFT_v1 file) |
| A YAML float (0.1) rounds a threshold differently in two places | floats are rejected by the loader; non-integers are quoted decimal strings |
| A PD value drifts away from the plan | Each PD source string names the plan and the section; the spec is drafted once and frozen after PB1's audit |
| The traceability register and the spec disagree | H-rows carry the same values; the [G]-sourced rows cite the page the spec cites |
| A licence claim is wrong and raw data is committed anyway | The register records the real terms (CC BY-NC-SA 4.0, non-commercial, ShareAlike), the project rule keeps raw market data out of git, and the row's retention column states it |
| Stub targets look like implemented features | Each stub prints `not implemented yet: PBn (...)` and exits 2; `make check` still runs the full suite |
| The 0B template accidentally edits the 0A spec | `specs/calibration_spec.yaml` is not opened for writing by PB0 (verified by `git status` at the end) |

## 6. Security checklist (adapted; frontend layer N/A)

| Check | PB0 response |
|---|---|
| Input validation | The only input is `specs/crypto_spec.yaml`: a SafeLoader-based YAML load with duplicate-key rejection, a strict section allow-list, strict leaf-key allow-lists and type checks; unknown sections/keys are errors, not warnings |
| Output/injection | No SQL, no shell, no network, no templating in PB0 code; the loader returns data structures only |
| Secrets | PB0 reads no secret, no `.env`; the licence verification used unauthenticated public URLs and printed no credentials |
| Auth/authz | N/A (local library code, no service) |
| Rate limiting | N/A in code; the licence registry records read-only public documents |
| Audit logging | `spec_hash` is the audit handle; every run records spec path, status and hash |

## 7. How each PB0 acceptance test in the plan is satisfied

| Plan PB0 acceptance item | Where satisfied |
|---|---|
| Charter, plan and spec exist | `docs/charter_phase0b.md` (new), `docs/plan_phase0b.md` (frozen, untouched), `specs/crypto_spec.yaml` (new) |
| Every later-PB parameter appears in the spec with a [G] page or the frozen-default label | The spec carries the [G p.35] block, [G pp.13–19] numbers and PD1–PD29; `tests/unit/crypto/test_spec.py` asserts every leaf's source and the verbatim [G p.35] values; `docs/traceability.md` H36+ mirrors them |
| No [G] number is altered | Verbatim values in the spec + the test pinning `50/90/30/10000000/1.0/0.10/0.001` and the [G p.18] cost example |
| The plan_phase0a §3.3 traceability acceptance test is extended to the 0B rows | `docs/traceability.md` sections 3.1 (H-rows) and 4 (T-rows), with the same Source and Status columns |
| The loader honours the freeze discipline and the format | `src/aiquant/crypto/spec.py`, `tests/unit/crypto/test_spec.py` (draft refuses, frozen loads, canonical hash stable, YAML float rejected, missing path raises) |
| Registers are current before acquisition | `docs/data_license_register.md` rows, `docs/exceptions.md` E4/E5, `Makefile` stubs |
