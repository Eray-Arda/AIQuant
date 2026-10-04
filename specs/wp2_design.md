# WP2 design: NYSE calendar and the four clocks

Status: builder deliverable, written before code (fullstack-guardian step 3). Frontend perspective: N/A (no UI). Backend and Security perspectives apply.

Sources: [G] = `docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf` (pages 6, 7, 8, 17 read; [O] not used). Plan = `docs/plan_phase0a.md` (section 1 ground rules, WP2). Traceability rows served: T17, T20, H18, H19 (and T60 for the WP2 share of "calendars"). Rows are not edited by this WP; status changes are listed in section 10 for the orchestrator.

Where [G] does not specify something this document says "not specified in [G]". Anything that is a choice rather than a [G] provision is listed in section 9. There are two open SPEC AMBIGUITIES (9.1 and 9.2) and one UNRESOLVED sign-off value (H19, the operational delay). None of them has a default value in code.

## 1. Scope

In scope:

1. `src/aiquant/calendar/nyse.py`: the NYSE (`XNYS`) session calendar, a thin wrapper over `exchange_calendars` (version pinned in `uv.lock`). Sessions, holidays, early closes and the DST-correct session open/close instants in UTC [G p.6: "The equity calendar must handle holidays and daylight saving time before converting to UTC"].
2. `src/aiquant/clocks.py`: the four clocks `event_time`, `published_at`, `available_at`, `ingested_at` [G p.6], their validation [G p.7], and the two availability rules [G p.6]: from a filing date only, and from a precise acceptance timestamp.
3. `calendar_version()`: a single string naming the library version and the calendar bounds, for run manifests ([G p.26] "calendar versions"; plan WP1 `RunManifest`).

Out of scope: the decision schedule itself (which instants are "scheduled decisions" is a calibration-spec choice, plan WP8; WP2 only accepts it as a callable), the statement-version join (WP7), the operational delay value (sign-off item (c), H19), any network access, any data under `data/`.

## 2. Module map

| Module | Contents |
|---|---|
| `src/aiquant/calendar/nyse.py` | Constants `CALENDAR_START`, `CALENDAR_END`; errors `CalendarBoundsError`, `NotASessionError`; functions `sessions`, `is_session`, `next_session`, `previous_session`, `session_open_utc`, `session_close_utc`, `last_session_of_month`, `month_end_sessions`, `first_session_opening_at_or_after`, `calendar_version`. |
| `src/aiquant/calendar/__init__.py` | Docstring only (re-exports are not needed; importers use `aiquant.calendar.nyse`). |
| `src/aiquant/clocks.py` | `ObservationClocks` (frozen dataclass), `ClockError`, `AvailabilityInstant` (StrEnum), `DecisionSchedule` (type alias), `available_from_filing_date`, `available_from_acceptance_timestamp`, `is_available`. |

Dependency direction: `clocks` imports `calendar.nyse`; never the reverse. `calendar.nyse` imports only the stdlib and `exchange_calendars`. `clocks` does not import `aiquant.utc` (that module only exposes a formatter); the small UTC check is local and follows the same contract (aware, offset exactly zero, never silently converted).

## 3. Data contracts

### 3.1 Calendar bounds (engineering constants, not research thresholds)

| Constant | Value | Why |
|---|---|---|
| `CALENDAR_START` | `1990-01-01` | Covers every equity history Phase 0A can obtain (SimFin, French/OSAP/JKP overlap windows) with margin. First library session in range is 1990-01-02. |
| `CALENDAR_END` | `2026-12-31` | The end of the year of the guide date (4 Oct 2026). Phase 0A is a historical validation, so no session after it is needed. Sessions after the build date are produced by the library's own rule engine, not by observation, so the bound is kept near the present instead of extending it for convenience. Moving the bound is an explicit code change that changes `calendar_version()`. |

Why explicit bounds: `exchange_calendars.get_calendar("XNYS")` with no arguments uses a rolling window (today minus 20 years to today plus 1 year; observed here: `2006-10-04` to `2027-10-04` on the build date). That makes the available date range, and therefore which dates raise, depend on the wall clock: a nondeterminism defect (plan section 1 rule 7). The wrapper always passes `start=CALENDAR_START, end=CALENDAR_END`. Verified: the library's `bound_min()` and `bound_max()` for XNYS are both `None` (no hard limit), so the bounds are ours to set.

Never extrapolate: any date argument outside `[CALENDAR_START, CALENDAR_END]`, and any "next/previous session" request whose answer would fall outside the bounds, raises `CalendarBoundsError`. There is no clamping and no fallback to a weekday rule.

### 3.2 Types

- Calendar dates are `datetime.date`. A `datetime` is rejected with `TypeError` (a `datetime` is a `date` subclass; accepting it would hide a time-of-day and time-zone decision).
- Instants are `datetime` objects with `tzinfo` set and UTC offset exactly zero. Returned instants always carry `datetime.UTC`.
- Returned collections are tuples of `date` (immutable).
- Names carry units where they are not the guide's own field names: `session_open_utc`, `session_close_utc`, `accepted_at_utc`, `decision_time_utc`, `operational_delay` (a `timedelta`). The four clock fields keep the guide's names ([G p.6]); their docstring states "tz-aware UTC".

### 3.3 `ObservationClocks` ([G p.6, 7])

Frozen dataclass, fields in this order, all `datetime`, all tz-aware UTC:

| Field | Meaning [G p.6] |
|---|---|
| `event_time` | what the observation describes (e.g. a fiscal period end). |
| `published_at` | when it became public. |
| `available_at` | when the simulated process could use it. The only clock used for decisions. |
| `ingested_at` | when this project downloaded it. Provenance only. |

`ingested_at` is validated for type and UTC only. It is never compared with the other three, and no function in `clocks.py` reads it for availability. [G p.6]: "ingested_at is provenance, not automatically the historical trading timestamp".

### 3.4 `AvailabilityInstant` (StrEnum)

`NEXT_SESSION_OPEN = "next_session_open"`, `NEXT_SESSION_CLOSE = "next_session_close"`. A required keyword argument of `available_from_filing_date`. No default (section 9.1).

### 3.5 `DecisionSchedule`

`Callable[[datetime], datetime]`: given an instant (tz-aware UTC), return the first scheduled decision instant at or after it (tz-aware UTC). The caller supplies it. Contract checked by `available_from_acceptance_timestamp`: returned value must be tz-aware UTC and not earlier than the input, else `ClockError`. The "strictly after" reading of D12 (4.4) is built on top of this contract by asking again one microsecond later, so the callable's contract does not change.

## 4. Behaviour

### 4.1 Calendar API (`nyse.py`)

| Function | Result |
|---|---|
| `sessions(start, end)` | All NYSE sessions with `start <= session <= end` (both inclusive), ascending, as a tuple of `date`. `start > end` is a `ValueError`; both must be within the bounds. |
| `is_session(d)` | `True` if `d` is an NYSE session. Weekends, full holidays and special closures give `False`. Raises if `d` is outside the bounds. |
| `next_session(d)` | The first session strictly after `d`. `d` may be any in-bounds calendar date (session or not). Raises `CalendarBoundsError` if no session exists in the bounds after `d`. |
| `previous_session(d)` | The last session strictly before `d`. Same rules. |
| `session_open_utc(session)` / `session_close_utc(session)` | tz-aware UTC open and close of that session, with early closes and DST applied by the library. `session` must be a session, else `NotASessionError`. |
| `last_session_of_month(year, month)` | The last session of that calendar month. The whole calendar month must lie in the bounds, else `CalendarBoundsError`. |
| `month_end_sessions(start, end)` | The last session of each calendar month, restricted to those that fall in `[start, end]`, ascending. A window that ends mid-month does not include that month's end session. |
| `first_session_opening_at_or_after(instant_utc)` | The first session whose open instant is `>= instant_utc`. |
| `first_session_opening_after(instant_utc)` | The first session whose open instant is `> instant_utc` (strictly later). Used by the filing-date rule (D13). |
| `calendar_version()` | See 4.2. |

Implementation notes. The wrapper builds, once, an immutable snapshot (tuples of session dates, open instants, close instants) from the library with the fixed bounds, and answers every query from it with `bisect`. Reasons: it avoids the library's `NotSessionError` rules for non-session inputs, gives one conversion point from pandas timestamps to stdlib types, and makes the fingerprint (4.2) cover exactly the data the wrapper serves. The snapshot is loaded behind `functools.cache`; it is immutable and a pure function of the pinned library and the constants, so it is not hidden mutable state.

Sessions, holidays, early closes and special closures come from the library; the wrapper does not re-implement any holiday rule. Tests compare the library against a hard-coded list of the official NYSE holidays and early closes (section 7), so a library regression is caught rather than trusted.

### 4.2 `calendar_version()`

One string, stable for a given lockfile, for example:

`exchange_calendars=4.13.2;calendar=XNYS;start=1990-01-01;end=2026-12-31;schedule_sha256=<16 hex>`

- `exchange_calendars=` is `importlib.metadata.version("exchange-calendars")`, the version installed from `uv.lock` (4.13.2 at build; `pyproject.toml` pins `exchange-calendars==4.13.2` exactly, so a version change is a deliberate, logged edit).
- `start`/`end` are the bounds of 3.1.
- `schedule_sha256` is the first 16 hex characters of SHA-256 over the lines `session,open_utc_iso,close_utc_iso` for every session in the bounds. It detects a change of the served schedule that a version string alone would miss (the same version cannot change data, but a different version that changes a holiday or an early close does). It is a fingerprint of the data actually used, not a security control. A test pins the value so a calendar-data change must be noticed and re-acknowledged, never absorbed silently.

### 4.3 `available_from_filing_date` ([G p.6], H18)

Guide text, verbatim: "When only a filing date is supplied, make the data usable after the end of that local calendar day plus one trading session." Plan WP2 and traceability T20/H18 repeat it without adding detail.

Signature: `available_from_filing_date(filing_date_local: date, tz: str = "America/New_York", *, availability_instant: AvailabilityInstant) -> datetime`.

Definition implemented (the part that is unambiguous):

1. `day_end_utc` = the instant at which `filing_date_local` ends in zone `tz`, i.e. local midnight at the start of `filing_date_local + 1 day`, converted to UTC (DST handled by `zoneinfo`).
2. `S` = the first NYSE session whose open instant is strictly `> day_end_utc` (D13; `>`, not `>=`). For `tz = "America/New_York"` this is exactly "the first session strictly after the filing date": it skips the filing date itself even when it is a session, weekends, holidays and special closures (no NY midnight ever equals an open, so D9 behaviour is unchanged). For another zone it is the first session that opens after the local day has ended, which is the conservative reading: a session opening at the very instant the day ends (for example `tz="Australia/Adelaide"`, 2024-03-11, local midnight 13:30Z equal to the New York open) is skipped in favour of the following session, so the result is always strictly later than the end of the local filing day (I6).

`tz` must be a `str` naming an IANA zone (`TypeError` otherwise); a malformed, directory-like or unknown key (`"America"`, `""`, `"../x"`, `"Not/AZone"`) is a `ValueError` whose message names `tz`. No `OSError` from the tz database leaks.
3. The result is an instant of session `S` selected by `availability_instant`.

What the guide leaves open (SPEC AMBIGUITY 9.1): the exact instant within `S`.

| Interpretation | `availability_instant` | `available_at` | Reading of "plus one trading session" |
|---|---|---|---|
| A | `NEXT_SESSION_OPEN` | open of `S` | The one trading session is the waiting period that must elapse before use starts: the data are usable from the moment `S` begins. |
| B | `NEXT_SESSION_CLOSE` | close of `S` | The one trading session is a whole session that must be completed after the day ends: the data are usable once `S` has finished. B is the more conservative reading (never earlier than A). |

Both are implemented. The parameter has no default, so every call site must state the interpretation. No choice was made silently. The orchestrator must obtain a decision and freeze it in `specs/calibration_spec.yaml`.

Practical weight of the choice: the plan's decisions are made at the last session close of a month [G p.8]. `is_available` uses `available_at <= decision_time`, so for a decision exactly at a session close, A and B give the same answer for every filing date whose `S` is that session or earlier. They differ only for decisions between the open and the close of `S` (intraday or open-time decisions) and for a filing whose `S` is the decision session itself with a decision before its close. The test file records one worked example of each case.

### 4.4 `available_from_acceptance_timestamp` ([G p.6], H19)

Guide text: "With a precise accepted timestamp, add a fixed operational delay and use the next scheduled decision."

Signature: `available_from_acceptance_timestamp(accepted_at_utc: datetime, operational_delay: timedelta, decision_schedule: DecisionSchedule) -> datetime`.

1. `accepted_at_utc` must be tz-aware UTC; `operational_delay` must be a `timedelta` that is `>= 0` (a negative delay would make the data available before they were accepted).
2. `ready_utc = accepted_at_utc + operational_delay`.
3. The result is the first decision strictly after `ready_utc` (D12, conservative reading of "the next scheduled decision" [G p.6]). The schedule is called with `ready_utc`; if it returns `ready_utc` itself (the filing is ready exactly at a decision instant), it is called once more with `ready_utc + 1 microsecond`, and that answer is used. Both answers are validated per 3.5. A filing accepted exactly at a decision instant with delay zero is therefore used at the FOLLOWING decision, never at that instant.

`operational_delay` has no default. Its value is UNRESOLVED (traceability H19, sign-off item (c)); [G] says "a fixed operational delay" without a number, and WP2 contains no number. A zero delay is accepted as a value the caller may deliberately choose; it is not a default (H19 stays UNRESOLVED; D12 only fixes the "next decision" reading).

### 4.5 `is_available(clocks, decision_time_utc)`

`clocks.available_at <= decision_time_utc` (equality counts as available, consistent with the join rule "available_at <= d" [G p.6]). `decision_time_utc` must be tz-aware UTC. Reads only `available_at`.

## 5. Invariants

I1. Every returned and stored instant is tz-aware with `datetime.UTC`.
I2. `ObservationClocks`: `available_at >= published_at` and `available_at >= event_time` (the [G p.7] invariant, see 9.2). `published_at >= event_time` is NOT enforced: [G] does not state it, and a forward-looking observation (not used in Phase 0A) may be published before its event time.
I3. Availability depends on `available_at` only. Changing `ingested_at` never changes `is_available`. `available_from_*` functions do not take an ingestion time.
I4. `session_open_utc(s) < session_close_utc(s)`, and the close is on the same UTC date as the open for every NYSE session in the bounds.
I5. `next_session(d) > d`, `previous_session(d) < d`, both are sessions, and no session lies strictly between `d` and the result.
I6. `available_from_filing_date(...)` is strictly later than the end of the local filing day in `tz`, for either `availability_instant` and every zone (including a session that opens exactly at the end of the day, D13). `available_from_acceptance_timestamp(...)` is strictly later than `accepted_at_utc + operational_delay` (D12).
I7. No date outside `[CALENDAR_START, CALENDAR_END]` is ever answered.
I8. Frozen dataclass: `dataclasses.replace` re-runs validation, so a derived value cannot violate I1/I2.

## 6. Failure modes (all raise; nothing is swallowed, nothing is clamped)

| Condition | Exception |
|---|---|
| Non-`date` argument, `datetime` passed where a `date` is required, non-`datetime` where an instant is required, non-`timedelta` delay | `TypeError` |
| Naive datetime, or tz-aware datetime with non-zero UTC offset (never silently converted) | `ValueError` (message names the argument) |
| Date outside the bounds; next/previous session or month end outside the bounds | `CalendarBoundsError` (subclass of `ValueError`) |
| `start > end` in `sessions` / `month_end_sessions` | `ValueError` |
| `session_open_utc` / `session_close_utc` on a non-session date | `NotASessionError` (subclass of `ValueError`) |
| Month outside 1..12 | `ValueError` |
| `tz` is not a `str` | `TypeError` (message names `tz`) |
| Unknown, malformed or directory-like time-zone key in `tz` (`"America"`, `""`, `"../x"`, `"Not/AZone"`) | `ValueError` (message names `tz`) |
| Negative `operational_delay` | `ValueError` |
| `available_at < published_at` or `available_at < event_time` | `ClockError` (subclass of `ValueError`) |
| `decision_schedule` returns naive/non-UTC value, or a value earlier than its input | `ClockError` |

No retries, sleeps, network access, files, environment variables or secrets are involved. All inputs are validated at the function boundary (the Security perspective of the workflow reduces to input validation and fail-closed behaviour here).

## 7. Acceptance tests (plan WP2 "Tests") to code

| Plan test | Test location (all under `tests/unit/`) |
|---|---|
| Known holidays and early closes for several years, checked against the published NYSE calendar | `calendar/test_nyse_holidays.py`: hard-coded official lists for 2024, 2025 and 2026 (full holidays and 13:00 ET early closes with an explicit expected UTC close per date), hard-coded 2018-2023 checks (Juneteenth 2021/2022/2023, Christmas and New Year observance 2021-2023, July 2019/2020, Good Fridays 2019-2023, Thanksgiving Fridays 2019-2023), plus the special closures 2001-09-11..14, 2004-06-11, 2007-01-02, 2012-10-29/30, 2018-12-05, 2025-01-09; each date is also compared with `is_session` and with the library directly. Every other weekday in 2024 and 2025 must be a session (nothing extra is missing). |
| DST transition dates | `calendar/test_nyse_sessions.py`: close 2024-03-08 21:00Z vs 2024-03-11 20:00Z; 2024-11-01 20:00Z vs 2024-11-04 21:00Z; opens 14:30Z/13:30Z; early closes 2024-07-03 17:00Z, 2024-11-29 18:00Z, 2024-12-24 18:00Z. |
| A filing on a Friday or before a holiday maps to the correct session | `test_clocks.py`: Friday 2024-03-08 (also a DST week), Saturday, the day before Independence Day, the holiday itself, Good Friday, the day before Thanksgiving (early close next), year end into 2026-01-02, non-NY zones, and the bound error at 2026-12-31. Both `availability_instant` values. |
| available_at never before the information event (invariant [G p.7]) | `test_clocks.py`: `ObservationClocks` rejects `available_at < event_time` and `< published_at`, accepts equality, rejects naive and non-UTC, re-validates under `dataclasses.replace`; property test that filing-date availability is later than the filing date's end; `ingested_at` never changes `is_available`. |
| Bounds / no extrapolation | `calendar/test_nyse_bounds.py`. |
| `calendar_version` | `calendar/test_nyse_version.py`: contains the installed library version and the bounds; pinned fingerprint. |

Additional negative tests: naive datetime rejected at every instant-taking function; `datetime` passed as `date` rejected; negative delay; schedule contract violations; missing required arguments (signature inspection: `availability_instant`, `operational_delay`, `decision_schedule` have no default).

Property tests (Hypothesis, `derandomize=True`, so they are reproducible): I4 and I5 over the whole calendar range, I6 over random filing dates and both instants (compared against New York local midnight and against hard-coded weekday/holiday facts, not only against `next_session`), and `is_session` over 2024-2026 against weekdays minus a hard-coded closure list.

Determinism test: `tests/unit/calendar/tz_probe.py` is run in subprocesses with `TZ=Asia/Tokyo`, `TZ=America/New_York` and `TZ=Pacific/Kiritimati`; the calendar and clock results must be identical (nothing may read the process-local zone).

## 8. Quality gates

`uv run ruff check src tests/unit/calendar tests/unit/test_clocks.py`, `uv run ruff format --check` on the same paths, `uv run mypy --strict src`, `uv run pytest -q tests/unit/calendar tests/unit/test_clocks.py`. All annotated, Google-style docstrings, no hidden global state beyond the immutable `functools.cache`d snapshot, no randomness in production code.

## 9. Decisions not specified by [G] or the plan (for the decision log)

9.1 SPEC AMBIGUITY, filing-date availability instant (H18). [G p.6] says "usable after the end of that local calendar day plus one trading session". It does not say whether "plus one trading session" ends at the open or at the close of the first session after the day. Both are implemented as `availability_instant`, required, no default (4.3). Decision needed before WP7/WP8 freeze the spec.

9.2 SPEC AMBIGUITY (minor), what "the documented information event" is in [G p.7] ("available_at no earlier than the documented information event"). It can mean `event_time` (what the observation describes) or `published_at` (the documented public release). Implemented as the strict superset: both `available_at >= published_at` and `available_at >= event_time` are required, because each rejects only data that would be a look-ahead under one of the two readings, and Phase 0A has no forward-looking observations (a forecast whose `event_time` lies after its `published_at` would be rejected; relax `ClockError` check in `ObservationClocks.__post_init__` if Phase 1 ever needs that). `published_at >= event_time` is not enforced (not in [G]).

9.3 UNRESOLVED value (H19, sign-off item (c)): the operational delay. Required argument, no default, no number anywhere in WP2.

9.4 Engineering constants `CALENDAR_START = 1990-01-01` and `CALENDAR_END = 2026-12-31` (3.1). Not research thresholds; they carry no [G] page and are recorded here and in `calendar_version()`. To be logged in `docs/decision_log.md`.

9.5 Filing-date rule in a non-NY time zone (4.3, step 2): "first session whose open is at or after the end of the local day" is the project's reading of the generalisation; [G] only discusses a local calendar day without naming a zone. For `America/New_York` it equals "first session strictly after the filing date", which is the only case the equity pipeline needs.

9.6 `published_at >= event_time` is deliberately not required (5, I2).

9.7 Non-UTC aware datetimes are rejected rather than converted, following the project contract in `aiquant.utc` (explicit conversion by the caller keeps the evidence trail free of silent time-zone decisions).

9.8 Calendar data caveat: sessions after the build date (4 Oct 2026) within the bounds come from the library's holiday rules, not from observation; the library has no knowledge of a future ad hoc closure. They are listed here so nobody treats Oct to Dec 2026 as audited.

9.9 D12 (decision log): "the next scheduled decision" [G p.6] is read as the first decision strictly after `accepted_at + operational_delay`. Conservative: it never makes data usable at the very instant they became ready. The delay value itself stays UNRESOLVED (H19).

9.10 D13 (decision log): in `available_from_filing_date` the selected session's open must be strictly after the end of the local filing day (`>`). Conservative equality rule; no effect for `America/New_York` (D9).

## 10. Traceability status changes proposed (not made here)

- T17: `planned` to `built` (clocks, invariant I2; note 9.2).
- T20 and H18: `planned` to `built` with the open ambiguity 9.1 (H18 is "implemented as a required parameter, interpretation unresolved").
- H19: stays `UNRESOLVED` (required argument, no value).
- T60: the calendar part is built.
- New rows suggested: calendar bounds (9.4), the `published_at >= event_time` non-requirement (9.6).
