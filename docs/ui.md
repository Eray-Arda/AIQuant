# AIQuant UI — the admin console (v2) over v1's artifact dashboard

The UI is the programme's viewer, not a second source of truth. Its binding contract is **PD61**
(`docs/plan_phase1.md`):

> the UI is a read-only view over committed artifacts (registry, campaign records, evaluation
> packets, the Gate C record, the holdout receipt, PNL after paper trading). It invents no number
> and recalculates no statistic; every panel cites the artifact + digest it renders.

Everything below is a consequence of that sentence. Where a source is absent the UI says **why** it
is absent rather than showing a zero; where an artifact publishes only a digest the UI shows the
digest rather than a value; and where a statistic is withheld (U21) the UI withholds it too.

**v2 adds an operations console on top of v1's read-only dashboard.** v1 answers "what has the
programme produced". v2 answers the four questions an operator actually arrives with:

| Question | Panel | Source |
|---|---|---|
| **What is it doing now?** | Activity | `data/runs/jobs.json` — process liveness, log tails |
| **What has it tried?** | Trials | `data/registry.sqlite` — every candidate, read-only |
| **What has it found?** | Findings | the registry's promotion states, campaign records, the holdout receipt rows |
| **What did it cost?** | Campaigns | the C6 campaign records and the Gate C record |

Activity and Trials come **first** in the navigation, because they are the console's purpose. The v1
artifact panels are unchanged and live under their own **Artifacts** heading.

---

## Running it

```bash
cd ui
npm install
npm run index        # regenerate the digest index (v1 artifacts; see below)
npm run dev          # http://127.0.0.1:5173 — the app AND the console's data layer
```

`npm run dev` mounts the console's data layer **inside the Vite dev server**, so the API is
same-origin and the app's Content-Security-Policy needs no relaxation. That is the normal way to use
the console.

The standalone service serves the whole console from one process — the API, the artifacts and the
built bundle:

```bash
npm run build
npm run console                      # http://127.0.0.1:5174
npm run console -- --help            # every option
make console                         # install + build + serve, from the repository root
make console CONSOLE_ARGS="--repo-root /path/to/checkout --port 5174"
```

The repository root is derived from the service's own file location, never from `process.cwd()`, so
no absolute path is ever committed. `--repo-root` points the console at a **different checkout**,
which is the normal case while a run is in flight: the running job's `data/` and `reports/` are in
the checkout that launched it.

Other commands:

| Command | What it does |
|---|---|
| `npm run build` | type-check (`tsc --noEmit`, app + worker projects) then build the static bundle into `ui/dist/` |
| `npm run preview` | serve the built bundle **with the same middleware** (`vite preview`) |
| `npm test` | vitest — 25 files / **384 tests** |
| `npm run typecheck` | the app project and the worker project, both strict |
| `npm run index` | regenerate `src/generated/artifact-index.json` |
| `make ui` | install and build in one step from the repository root |

The dev server and the standalone service both bind `127.0.0.1`. They serve the repository's report
directory, so exposing either on a wider interface would expose those files too.

---

## The read-only guarantee

There is no write path. Not "the UI does not write" — there is no code that could.

**At the console level** (the data layer, `ui/scripts/console-*.mjs`), six properties, each asserted
by a test rather than promised by a comment:

1. **`GET` and `HEAD` only.** Every other method gets `405` with `Allow: GET, HEAD`, on every
   surface — the JSON API, the artifact middleware and the static bundle alike.
2. **No shell execution.** The service never imports `node:child_process` and never calls `spawn`,
   `exec`, `execFile` or `fork`. `console-server.test.mjs` asserts that against the service's own
   source. The single process-related call in the whole data layer is `process.kill(pid, 0)`; signal
   0 delivers nothing, so it is an existence probe, not an action.
3. **The registry is never opened in place.** It is copied into the service's own temporary
   directory and the **copy** is opened with `file:…?mode=ro` and `readOnly: true`. See
   *Why the registry is copied* below — this is not caution, it is the only way to read a WAL
   database without writing to the repository.
4. **Nothing is written outside the service's own temporary directory.** That directory holds
   registry snapshots and nothing else. `console-server.test.mjs` walks the whole repository tree
   before and after exercising every endpoint and asserts it is byte-for-byte unchanged.
5. **`127.0.0.1` only.** The listener binds the loopback address.
6. **Every response carries its provenance** — the file, its SHA-256, its size and its mtime — so a
   viewer can check any number against the bytes it came from.

**At the artifact level** (v1, unchanged): the server answers `GET`/`HEAD` only; it serves a closed
allow-list of two roots (`reports/`, `data/reports/`) and a closed allow-list of extensions;
traversal, absolute paths, backslashes, NUL bytes and bad percent-encoding are refused before the
filesystem is touched, and symlinks that resolve outside the allowed roots are refused after it;
directory requests get a `404`, never a listing; every refusal is the same uniform `404`, so nothing
is revealed by probing.

**In the browser**: `ui/src/artifacts/read.ts` (artifacts) and `ui/src/console/client.ts` (the
console API) are the only two places the app calls `fetch`. Both issue `GET` with `cache:
"no-store"`, `credentials: "omit"` and `redirect: "error"`. There is no CDN, no analytics, no
external font, no telemetry and no credential of any kind. `ui/index.html` pins a
Content-Security-Policy that allows only same-origin resources, and the console API is mounted
same-origin precisely so that policy never has to be widened.

### Why the registry is copied

The C1 registry is a **WAL-mode** SQLite database (`Registry.__init__` sets
`PRAGMA journal_mode = WAL`). SQLite cannot read a WAL database without its `-shm` shared-memory
file, and if `-shm` is absent it **creates** it. A plain read-only open would therefore drop
`data/registry.sqlite-shm` next to the live registry — a repository write caused by nothing but
looking at it.

So the console copies the database (plus its `-wal`, so no committed frame is missed) into its own
temporary directory and opens the copy. The live registry is only ever opened for **reading bytes**.
`mode=ro` is kept on the copy as a second line of defence: a write against it fails with
`attempt to write a readonly database`, which is what the read-only test asserts.

`console-registry.test.mjs` proves this against a source with a **live writer holding the WAL open**:
after a read, the source directory contains exactly the files it contained before, at exactly the
same sizes, and no `-shm` or `-wal` has appeared.

The 160 MB registry is copied through the kernel (`copyFileSync`) and hashed by streaming, so no
third of a gigabyte is ever resident. A snapshot is named after the source's size, mtime and WAL
size, so re-reading an unchanged registry reuses it instead of accumulating copies.

### Pointing the UI at a different checkout

Both bases are configurable:

```bash
VITE_ARTIFACT_BASE=http://127.0.0.1:8080/artifacts npm run dev
VITE_CONSOLE_BASE=http://127.0.0.1:5174/console npm run dev
```

`VITE_CONSOLE_BASE` exists only for the case the default cannot cover: a bundle served from
somewhere else that must reach a console service on another port. In both provided modes
(`npm run dev`, `npm run console`) the default holds and nothing needs configuring.

---

## The console API

Served under `/console` by the standalone service, and at the same origin by the dev server.
`GET /console/about` returns this as data, including the guarantees above.

| Endpoint | What it returns |
|---|---|
| `GET /console/about` | the contract: method allow-list, endpoints, resolved roots, guarantees |
| `GET /console/overview` | the first-load summary: jobs and how many are running, candidates and promotions, which records exist |
| `GET /console/activity` | `data/runs/jobs.json` — per job: liveness verdict **and its basis**, elapsed time, declared artifacts, a bounded log tail |
| `GET /console/trials` | the registry, read-only: every candidate with its family, state, DSL source and parentage |
| `GET /console/findings` | promoted candidates, the shortlist, the holdout receipt rows, and the declared-but-unbuilt records |
| `GET /console/campaigns` | the C6 campaign records (stages, critic block, promotions, runtime/cost) and the Gate C record |
| `GET /artifacts/*` | the v1 artifact middleware (unchanged) |
| `GET /*` | the built bundle in `ui/dist/` |

Every JSON response is `no-store`, `nosniff`, and carries `Content-Security-Policy: default-src
'none'; sandbox` — an API response is data, never a document, and may load nothing.

### The jobs manifest — `data/runs/jobs.json`

Gitignored: a **launcher** owns it, not git. The console only ever reads it. `ui/jobs.example.json`
is a copyable example carrying the schema notes; the schema itself is enforced by
`normaliseJob` in `ui/scripts/console-jobs.mjs`.

```json
{
  "schema_version": 1,
  "jobs": [
    {
      "id": "pb5-baselines-pair",
      "label": "PB5 frozen baselines — the concurrent pair A + B",
      "phase": "0B",
      "command": "zsh /tmp/pb5_pair_conc.sh",
      "started_at_utc": "2026-10-12T13:33:18Z",
      "pid": 20629,
      "pid_file": null,
      "log_path": "/tmp/pb5_pair_conc.log",
      "artifacts": ["reports/pb5/baselines.json", "reports/pb5/baselines.md", "reports/pb5/baseline_freeze.json"],
      "expected_completion_utc": null,
      "notes": "attempt 2, detached from the clean tip"
    }
  ]
}
```

| Field | Required | Notes |
|---|---|---|
| `id` | yes | stable; the key the liveness history is tracked under |
| `label` | yes | what a viewer reads first |
| `phase` | yes | `"0A"` … `"1"` |
| `command` | yes | the command line, verbatim — the entry says what was actually run |
| `started_at_utc` | yes | ISO 8601 **UTC**. A local time here reads as the future and the panel says so |
| `log_path` | yes | `repo:<rel>` \| `tmp:<rel>` \| `<repo-relative>` \| an absolute path |
| `artifacts` | yes | repository-relative, under `reports/` or `data/reports/` (may be empty) |
| `pid` | one of | the process whose existence decides liveness |
| `pid_file` | one of | a file containing the pid, for a launcher that writes one |
| `expected_completion_utc`, `notes` | no | free text |

**At least one of `pid` / `pid_file`** is needed for liveness to be *establishable*. With neither,
the panel reports "cannot be established" rather than inferring anything from the log.

A malformed **entry** is quarantined and rendered as an invalid entry beside the jobs that did load —
one bad entry never blanks the panel. A manifest that is not JSON, has the wrong `schema_version`, or
has no `jobs` array is an error, reported as one.

How future launchers write it:

```bash
# A launcher writes one entry per process whose liveness you want to watch.
python - <<'PY'
import json, os, pathlib
path = pathlib.Path("data/runs/jobs.json")
doc = json.loads(path.read_text()) if path.exists() else {"schema_version": 1, "jobs": []}
doc["jobs"].append({
    "id": "my-job", "label": "…", "phase": "1",
    "command": " ".join(__import__("sys").argv),
    "started_at_utc": __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "pid": os.getpid(), "pid_file": None,
    "log_path": "tmp:my-job.log", "artifacts": [],
    "expected_completion_utc": None, "notes": None,
})
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(doc, indent=2) + "\n")
PY
```

Declare the **child that writes the log you will actually read**. A launcher that forks its real work
into workers and then waits will correctly report *"running · no output"* — a true statement about
the parent, and not the one a viewer wants. The console does not hide that; it is the manifest
author's job to name the right process.

### Liveness: a fresh log is not liveness

A log file left behind by a dead job keeps its last mtime forever, and for the first minutes of a
long run that mtime looks perfectly recent. So:

- the **pid** decides whether the process exists, and a dead pid is **never** reported as running —
  not when the log looks fresh, not on a first poll, not ever;
- the **log only corroborates**: did it advance between two observations?
- **advancing is `null` until a second observation exists**, because one sample cannot tell a growing
  file from a frozen one. The panel says "not yet observed twice" rather than "stalled".

| Verdict | Basis |
|---|---|
| `running` | the pid is alive **and** the log advanced between the two observations |
| `running_stalled` | the pid is alive, but the log did not grow between the two observations |
| `running_unconfirmed` | the pid is alive; the log has not been observed twice yet, or could not be read |
| `not_running` | the pid does not exist (rendered in a **neutral** tone: finishing is the normal end of a job) |
| `unknown` | no pid and no pid_file, so liveness cannot be established from this entry |
| `error` | the pid's existence could not be established |

The tail is the last **8 KiB** by default (ceiling 64 KiB, `--log-tail-bytes`), never the whole file,
and the response always states the **byte range actually returned** — a partial first line is dropped
and the range moves with it, so the range describes the bytes on screen, not the bytes read.

### Reading the log tail honestly

`byte_range: {start, end, total_bytes, returned_bytes}` is of the **returned** text. `truncated:
true` means the head is hidden, and the panel prints "truncated: the first N bytes are not shown"
rather than silently presenting a window as the whole file.

### Path safety

`log_path` and `pid_file` may name an absolute path (the pair's log really is
`/tmp/pb5_pair_conc.log`) and are validated the same way regardless of spelling: `..`, NUL bytes and
backslashes are refused textually, then the resolved path must sit inside the repository, the system
temporary directory or `/tmp` — with symlinks resolved. A path that escapes is refused, and the
panel says the path was refused rather than showing an empty log.

Job `artifacts` use the **v1 artifact rule verbatim** (the closed two-root allow-list and extension
list), so a manifest cannot turn the panel into a file browser for the rest of the disk. An artifact
the job has not written yet is `absent` ("not produced yet"); a path outside the roots is `refused`.
The two are different states and are rendered differently.

---

## The panels

Each panel renders only what its source states. Layout is the only transformation; there is no
aggregation across sources, no recomputed statistic and no derived series.

### Activity — `data/runs/jobs.json`, polled every 5 s

The run cards: label, id, phase, the command, a verdict chip **and the basis the service gave for
it**, the pid with an `exists` / `does not exist` chip and where the pid came from, elapsed time
since start (labelled "how long ago it started, not how long it ran" for a job that has exited), how
long since the last log write, whether the log is advancing and over what observation window, the
declared artifacts with their state, and the bounded log tail with its byte range.

The panel is **live**: it re-reads every 5 seconds and prints the time of the reading. A failed
refresh does not blank the view — the last good document stays on screen with the error beside it,
because replacing live data with an empty state on a transient failure is a worse lie than slightly
stale data with its timestamp.

### Trials — `data/registry.sqlite`, read-only, polled every 5 s

Per candidate, from the registry's own columns and JSON rows:

- **the state** from `trial_attempt.outcome`, **beside** the state derived from the event log (the
  last `to_state` for that entity, exactly as `Registry.current_state` derives it). The two are
  written by different code paths, so a **disagreement is surfaced with a banner** rather than
  silently resolved.
- **the family**, `parent_ids`, `mechanism`, `expected_sign` and `falsification_condition` from
  `hypothesis.row_json`.
- **the selection history**: `retry_of` with its predecessor state, `reuses_evaluation_of`, and the
  full event log with each transition's from/to state, `from_state: null` labelled *initial* rather
  than missing.
- **the DSL source** from `trial_specification.row_json.canonical_dsl`.
- the returned gate values, the recorded rejection reasons, the recorded cost and latency, and the
  proposer/compiler provenance.

The registry's **lifecycle** is drawn from the registry's own machine: the twelve states, the twelve
allowed transitions, the terminal states, and the eight display stages used for the stepper
(`TRIAL_CHAIN_STAGES` / `TRIAL_FIRST_POSITION`, transcribed, not invented — `rejected` appears in two
stages but is one state, and the registry's own "first position" rule places it).

Counts are labelled **"tally of the rows rendered below"**. That is what they are: a formatter of the
rows on screen, never a statistic. When the registry holds more attempts than one response may carry
(200 by default, 2000 ceiling, `--candidate-limit`), the panel says it truncated rather than letting
a page pass for the whole record.

**Absent states, each distinct:** no registry at the path (with the explanation of how it is read);
a file that is not a SQLite database; a database with missing tables (warned, with the affected
columns shown as not stated); an unexpected `user_version`; and a registry that exists, has the
expected tables, and holds **zero candidates** — an empty search, not a failed read.

### The DSL renderer — a pure tokenizer, never an evaluation

`ui/src/dsl/tokenize.ts` splits a candidate's source into tokens, mirroring the frozen grammar's own
tokenizer: the same punctuation set in the same **longest-first** order (`<=` beats `<`), the same
identifier character classes, the same number rule with the sign-attachment case, the same `d`
window suffix that CR5 canonicalisation produces, and the same double-quoted-string rule (the
grammar has **no escape syntax**, and no string can appear in a valid expression).

Then it **classifies** each token against the same closed vocabularies the compiler uses, so the
labels on screen are the labels the compiler would apply:

| Role | Names |
|---|---|
| block key | `strategy`, `score`, `mask`, `portfolio`, `gross_limit`, `decision`, `execution` (the closed seven, CR7 order) |
| operator | `lag`, `trailing_mean`, `trailing_sd`, `delta`, `rank`, `zscore`, `sign`, `clip` |
| alias | `momentum` → resolved to `delta` before canonicalisation |
| boolean | `AND`, `OR`, `NOT` — **uppercase only**; lowercase forms are ordinary names |
| keyword | `days`, `n`, `universe`, `center`, `centered` |
| field | `close`, `ret_1d`, `volatility`, `quote_volume`, `dollar_volume`, `funding_rate`, `past_funding_sum`, `eligible` |
| windowed field | `past_funding_sum`, `volatility` — must be written in call form with `days=` |
| parameter | any other bare name — which is exactly what the compiler counts as a tunable parameter (R20) |
| refused surface | the 37 names the grammar recognises **and refuses** (`eval`, `subprocess`, `read_csv`, `open`, …) |

Three guarantees, each asserted by a test:

1. **The characters on screen are the characters stored.** Highlighting wraps tokens in `<span>`s and
   emits the whitespace *between* them verbatim from the source. Nothing is reflowed or re-ordered.
2. **It is never evaluated.** `DslSource.tsx` and `tokenize.ts` contain no `eval`, no `new Function`,
   no `import()`, no `require`, no `innerHTML`, no `dangerouslySetInnerHTML` and no timer — asserted
   against the files' own source. The spec's `UNRESTRICTED_CODE_EXECUTION` rule is enforced by the
   *service* never compiling anything; the console could not run a source even by accident.
3. **Identity is checked, not asserted.** When the record carries a `canonical_hash`, the component
   hashes the text it is about to display with Web Crypto and compares — which is CR9's own
   definition of that hash, applied to the bytes on screen. The badge reads **identity verified**,
   **identity MISMATCH**, **no digest recorded** (with the record's reason), or "not checkable here".
   `TrialsPanel.test.tsx` computes a real digest so a passing badge means the hash was genuinely
   taken.

A second, clearly-labelled rendering shows the same tokens with CR6 canonical spacing
(`name(arg, arg)`, `days=30d` unspaced, a folded rational tight as `-1/10` and an unfolded division
spaced as `1 / 0`). It is a **reading aid and says so**: the stored bytes above it are the source of
truth and the digest is over those. Canonical form is already one-key-per-line, so on a real record
the two agree — which is exactly why showing both is safe.

### Findings — three absences, three reasons

Everything is derived from a record: a promoted candidate is a `trial_attempt` row whose
`outcome` is one of `frozen_for_validation`, `frozen_for_holdout`, `final_decision`; the shortlist is
the `frozen_families` / `held_families` the campaign record itself publishes.

The panel's most important job is that **three missing things stay distinct**, because each is missing
for its own reason and collapsing them into one "not produced yet" is the failure this console exists
to prevent:

1. **The holdout receipt is not a file at all.** The sealed boundary writes it as rows —
   `holdout_access_receipt` plus a `holdout_access` / `exposed` event. The panel reads them from the
   registry. With no rows it says *no read has been recorded*, and names why that is correct: the
   real holdout is never read in Phase 0C (PD51).
2. **The shortlist freeze record (P3)** is declared in `docs/plan_phase1.md` with **no writer and no
   path** anywhere in the repository. The families it would freeze *are* published today, inside each
   campaign record, and that is what the panel shows — with the P3 obligation named as unmet.
3. **The Phase-1 / discovery record (P6)** is likewise declared with **no builder, no path and no
   schema**. The panel states that plainly. An operator who builds one can point the service at it
   with `--discovery-record <path>`, and the section lights up.

### Campaigns — the C6 records and the Gate C record

**Campaign records** come from the file `make calibrate` writes when asked:

```bash
uv run python -m aiquant.campaigns.cli --command calibrate \
    --records-out data/reports/campaigns/records.json --out-dir data/reports/campaigns
```

The runner writes **no file at all** unless `--records-out` is given (its `--out-dir` is the
world-table root, not a records file), so the panel's default is that documented convention and
`--records-path` overrides it. An absent file is reported as absent, with the flag that would
produce it — never as a run with zero campaigns.

Per campaign: the id, world, design, seed, scale and whether it reached the primary test; the
promotion block (`R_b`, `I_b`, and the `final_decision_reason`); the frozen and held families; the
proposer/compiler provenance; the writer's own **stage rows** with their `null_reasons`; the
candidate-level pass rates **each with its own denominator** (a rate over an empty denominator is
null with a reason, never `0/0`); and runtime/cost.

**The `critic` block (C6-R15)** gets its own section: `reviewed` / `accepted` / `refused`, the
per-check refusal counts, and the per-proposal **board** (`attempt_id`, `family`, `variant`,
`accepted`, `failed_checks`, `detail`). The panel states what the block means: the critic is a
propose-stage **filter** whose refusals are dropped before the pipeline sees them and never
evaluated, and whose verdicts **cannot promote** — the frozen decision function remains the only
thing that does (PD54). A record produced before the filter was wired carries **no `critic` key at
all**, and the panel says *"the record states no critic block"* rather than showing zeros.

**Runtime/cost** is rendered from `record.runtime_cost`. The Phase-1 campaign entry fills it with
**measured** values (`specs/p2_design.md` §16.4: the declared clock's wall seconds, the roles'
recorded calls and reported usage, the printed plans' own USD upper bounds, the counts' failure
rate, the workers actually used, and `null` + an explicit reason for the two [G p.32] terms this
path does not measure — memory peak and host cost). A record built by the certified runner (the C6
phases and the fixture campaigns) carries `null`, and the panel says *"the record states no runtime
measurement"* and adds that this is a measurement which does not exist — **not** a measurement of
zero. The Gate C record's own `runtime_and_cost` block is where the extrapolated figure lives, and
it is shown there.

**The Gate C record** is read from `reports/gate_c/gate_c.json`. It does not exist yet — the real
command refuses with `SPEC_NOT_FROZEN` while the spec is `DRAFT_v1`, and `reports/gate_c/README.md`
is explicit that no placeholder may be mistaken for a record. The panel therefore renders the
README's rule and reports the schema coverage: **which of the record's 21 required top-level
properties are present**, which is `0 of 21` today. When the record appears, its status, spec
identity, certified budget, exceptions, sign-offs and determinism block are rendered from the record
itself, and a record missing a required property is flagged.

### v1's artifact panels — unchanged, now under **Artifacts**

The Programme, Gate A, WP12, Equity, PB2, PB5, Gate B and Gate C panels are exactly as v1 built
them, digest badges included. Their contract is unchanged and is restated below.

---

## Digests: how a panel earns the word "verified"

None of the committed JSON records embeds its own file digest. They carry their *inputs'* digests —
`source_manifest.code_source_sha256`, `header.spec_file_sha256`, `daily_series_sha256` — but never a
hash of themselves, and Gate A's `determinism.regeneration_sha256` is explicitly the digest of the
record *excluding* its own determinism block. So the digest a panel cites has to come from somewhere
we control.

`npm run index` walks `ui/artifacts.manifest.json`, hashes each file's **bytes** and writes
`ui/src/generated/artifact-index.json`. At runtime the browser fetches the artifact, hashes the
bytes it actually received with Web Crypto, and compares. Hashing a parsed object would prove
nothing: a truncated file can still parse.

Every artifact section shows the path, the badge and the digest. Four states, and the difference
between them is the point:

| Badge | Meaning |
|---|---|
| **digest verified** | the bytes on screen hash to the digest the index recorded |
| **DIGEST MISMATCH** | they do not. The body still renders, under a banner saying it is unverified |
| **digest unavailable** | nothing was served, so there is nothing to hash |
| **not indexed** | bytes arrived but no digest was ever recorded for that path — this is **not** "verified" |

The mismatch state is not theoretical. Building v1, a worker-response correlation bug delivered one
runner artifact's bytes under another's heading; the badge caught it, and the fix is guarded by
`src/artifacts/worker-client.test.ts`.

---

## The v1 panels (unchanged)

### 1. Programme — no artifact of its own

Gate status is derived from **artifact presence**, and from nothing else. There is no stored
status that could drift out of date: a gate reads "produced" exactly when its record is in the
generated index. This panel reads the index and fetches no artifact, so it costs nothing to
open. It closes with the full manifest, so nothing the dashboard can read is hidden.

### 2. Gate A — `reports/gate_a/gate_a.json`

The A1/A2/A3 ledger rows (verdict, required evidence, decision-if-missing, whether it fired,
narrow exceptions, evidence pointers), the engine verdict with its four conditions, the
decision and its outcome basis, every exception, the record-local limitations and the
`limitations` object, the prohibited claims, the source manifest and the determinism block.

Two things are rendered with deliberate care:

- **The exceptions are split by the record's own `register_row` flag.** E1–E5 are rows of
  `docs/exceptions.md`; the `L-*` rows are limitations *of this record* and are shown under
  their own heading, never as register rows.
- **No sign-off can look signed.** Gate A is unsigned by design: `record_status` is
  `awaiting_controller_signature`, every `signature_status` is the schema-pinned const
  `CONTROLLER-SIGNOFF-REQUIRED`, and `decision.signed_by_controller` is `false`. The panel
  renders the marker verbatim next to an explicit "not signed", and only ever shows a
  signature when a row's `signature_status` is `SIGNED`.

### 3. WP12 reconciliation — `reports/wp12/packet.json`

The comparison readings (rho full-sample and last-window, beta and alpha with their
bootstrap intervals, mean and volatility ratios) for every factor × track × portfolio the
packet publishes; the 36-account net panel summary; one row per account with its ledger facts
and its segment rows; the packet's limitations.

**The U21 withheld notice is rendered prominently**, because it explains the shape of the
whole panel. `net_panel.combination.status` is the literal `withheld`: the conventions leave
the combination of an account's labelled segments for Sharpe, drawdown and turnover undecided,
so every statistic is published per segment. This panel therefore shows segment facts and the
account's own arithmetic, and never a combined figure — which is also why it could not compute
one even if it wanted to.

### 4. Equity reports — `reports/runner/{account_performance,performance,counts_and_distributions}.json`

**There is no equity curve on this page, and the panel says why.** No committed runner artifact
carries an equity series: each account publishes its daily series only as
`account.daily_series_sha256` plus `account.daily_observations` — a digest and a count. Drawing
a curve would be inventing one, so the panel draws none and shows the digest of the series that
is withheld.

What it does render: the 36-account panel (final equity, sessions, observations, the daily
series digest, per account), the summary counts, the U21 notice as the runner artifact states
it, the monthly signal distributions with their min/median/max, and one chart of the
**cumulative return** series the performance packet does publish — titled and captioned as a
return, explicitly not an equity level, and drawn on a single axis.

The three artifacts come from different code commits and are not one run, so **each section
prints its own provenance** rather than one shared footer.

### 5. Crypto universe (PB2) — `reports/pb2/universe.json`

The published counts (`header.dataset`, `contract_family_counts`), the input digests, the
gitignored membership log's digest and row count, the frozen eligibility parameters, the bias
diagnostic (labelled `diagnostic_only`), and the three big arrays — instruments, coverage, per
decision — paged rather than dumped.

**No total is computed.** The artifact publishes its own counts and those are what appear; a
coverage-row total this UI summed would be a number the writer never stated. Exact fractions
such as `excluded_notional.value_usd` render as fractions, never as decimals.

### 6. PB5 frozen baselines — `reports/pb5/{baselines,baseline_freeze}.json`

The artifact does not exist yet — the final pair is still running — so this panel is built
against the **writer's** contract (`src/aiquant/crypto/baselines/report.py` and
`baselines_cli.py`), not against a sample, and it lights up when the file appears.

It renders the identity header; the per-baseline summary (cumulative return, cumulative equity,
maximum drawdown and its window, worst day, worst week, Sharpe with its standard error) in the
writer's own `BASELINE_REPORT_ORDER` rather than in sorted-key order; the published series with
their first and last points; the freeze manifest with `frozen_before_search`; and a per-day
chart of `daily_net_account_returns`, one line per baseline.

Details that follow from the writer's rules:

- **The encoded number form is rendered through its `decimal` field with its exactness
  flagged.** A value above the 200-character fraction threshold is published as
  `{decimal, decimal_is_exact, fraction_chars, fraction_sha256}`; when `decimal_is_exact` is
  false the decimal is a rounded reading, and the UI says `≈15 s.f.` rather than presenting it
  as the value.
- **`{fraction_sha256}` alone is rendered as "digest only — exact value not published".** There
  is no number there, and rendering one would be invention.
- **`header.funding_coverage` is absent by design on a clean run** — the writer adds the block
  only when a settlement hole was recorded. The panel says exactly that, rather than implying
  coverage is unknown.

### 7. Gate B and Gate C — `reports/gate_b/gate_b.json`, `reports/gate_c/gate_c.json`, `reports/gate_c/c0b/*.json`

Gate C's own README sets the rule this panel follows — *"a failed or missing gate is reported,
never faked"* — so each renders the record's rows and verdicts when present and a clean empty state
when not.

Gate B: the B1/B2 ledger with the `[G p.34]` decision-if-missing texts, the engine-agreement
decomposition, the baseline verdicts, the decision, the exceptions, the sign-off rows and the
determinism block. Gate C: the C1/C2 rows, the certification designs with their published
Clopper–Pearson bounds (decided per design; the pooled figure is labelled information-only),
the power cells and the 1× MERNE pass rule, the certified budget, the per-S-item evidence map,
and the sign-off rows under the same `signature_status` convention as Gate A.

The C0b artifacts (`reports/gate_c/c0b/{partition_lock,merne,manifest}.json`) render the
measured partition lock with its regions and per-month coverage, and the MERNE measurement —
`merne_value` and `drag_daily` as the **exact reduced fractions** the writer publishes, with
their labelled display decimals shown as notes.

---

## Robustness

| Situation | What the user sees |
|---|---|
| A source is absent | The headline, the reason, and where the data would come from. No zero, no placeholder, no skeleton that could be mistaken for data |
| A job's process has exited | "not running" in a **neutral** chip, with the log still shown — finishing is normal, and the evidence stays visible |
| A pid is alive but the log is silent | "running · no output", with the observation window stated |
| No pid can be read from the entry | "cannot be established" — never inferred from the log |
| The log is longer than the tail window | The byte range, and "truncated: the first N bytes are not shown" |
| The registry is a WAL database | A copy is read in the service's temp directory; the repository is untouched |
| The registry holds no candidates | "The registry holds no candidates" — an empty search, not a failed read |
| A candidate's DSL never compiled | The reason the registry gives, and no code block at all |
| A DSL token the grammar refuses | Highlighted as a refused surface / unexpected character, with the reason, and the source still shown |
| A source's digest does not match | **identity MISMATCH** on the DSL, **DIGEST MISMATCH** on an artifact; the body still renders, marked unverified |
| A record states no critic block | "The record states no critic block", never zeros |
| A rate has an empty denominator | null with the record's reason — never `0/0` and never a zero |
| `runtime_cost` is null | "the record states no runtime measurement", and that it is not a measurement of zero |
| A record declares no measurement | `null` + reason, and the panel repeats the reason |
| A start time is in the future | "probably not UTC", with the offset — rather than an elapsed of zero |
| Digest mismatch | The body, under a banner naming both digests and saying it is unverified |
| Served but not in the index | The body, with a **not indexed** badge and a hint to run `npm run index` |
| Malformed JSON | A parse error naming the file — never an empty object standing in for it |
| A field the record does not state | "The record states no …", or a dash. Never a zero |
| A value with no numeric form | "digest only — exact value not published" |
| An approximate reading | The decimal with a `≈N s.f.` chip |
| A large artifact | Fetched only when its panel is opened, then read in a Web Worker. The PB2 audit is 6.9 MiB and the PB5 report is expected at 13–24 MiB |

The Web Worker is why concurrent reads carry a correlation id (`src/artifacts/protocol.ts`): one
worker serves every panel, and a panel mounting several artifacts has several requests in flight at
once. An uncorrelated answer is delivered to the wrong caller — which is exactly the bug v1's digest
badge caught, now guarded by tests.

---

## Tests

`npm test` — vitest, **25 files / 384 tests** (v1's 17 files / 214, plus 8 files / 170 for v2).
Component tests render into jsdom; the service tests declare `// @vitest-environment node` and run
against the real filesystem and a real HTTP server.

**v2 — the service (85 tests)**

- **The jobs manifest and liveness** (`console-jobs.test.mjs`, 35) — the schema's required fields
  and quarantined entries; `pidAlive` including `EPERM` meaning ALIVE and signal 0 being the probe;
  the tracker's `null` on a single observation, growth, in-place rewrite and per-job isolation; the
  verdict table, with **a dead pid never reported running** however fresh the log looks; and the
  bounded tail — the window, the stated byte range, the dropped partial first line, the ceiling, a
  missing file, a directory, and a growing file.
- **The registry, read-only** (`console-registry.test.mjs`, 20) — the twelve states and the promotion
  set; absent / too-small / non-SQLite sources; candidates with their family, state, DSL and derived
  state; the event history; tallies labelled as tallies; truncation; the holdout receipt rows; a
  wrong `user_version`; **and the read-only proofs**: no sidecar file appears next to a source with a
  live writer holding the WAL open, a write is refused on the reader's connection, the module's SQL
  literals contain no write statement and no write pragma, and the only sqlite open takes the
  snapshot path.
- **The service over HTTP** (`console-server.test.mjs`, 30) — every endpoint against a real server on
  an ephemeral port; `405` + `Allow` for every other method on every surface; the JSON envelope's
  headers; uniform `404`s; the honest absent states for all four sources; the live pair advancing
  from `running_unconfirmed` to `running` across two polls; **a dead pid with a fresh log reported as
  not running**; the bounded tail over real HTTP; a refused job path; an unwritten artifact reported
  as `absent` rather than `refused`; a future start time reported as probably-not-UTC; the whole
  repository tree unchanged after exercising every endpoint; artifact traversal refusals; and the
  source-level absence properties (**no `child_process`, no spawn/exec/fork, built-ins and siblings
  only, loopback binding**).
- **The DSL renderer** (`tokenize.test.ts`, 27) — the frozen vocabularies; the token stream on the
  pinned [G p.27] example, the scripted proposer's block and the reference library's fragments; the
  minus rule; longest-first punctuation; the `d` suffix; a `#` line, a string literal, an unterminated
  string and a malformed number each reported rather than thrown; adversarial input never throwing;
  the block structure, unknown keys and empty values; CR6 spacing being a no-op on a canonical
  source; and **no evaluation primitive in any of the three renderer files**.

**v2 — the panels (58 tests)** — `ActivityPanel` (13), `TrialsPanel` (18), `CampaignsPanel` (17),
`FindingsPanel` (10). Each covers the loaded state, the absent state and the panel's own honesty
claims: the dead pid that must not read as running; the state-disagreement banner; a candidate whose
DSL never compiled; a real digest comparison; the critic block and its absence; `runtime_cost: null`
being a missing measurement and not a zero; and the P3/P6 absences carrying their own reasons.

**v1 (214 tests, unchanged)** — the index generator, the path rules, the middleware, the digest
verifier, the read path, the worker client, the formatters, the encoded-number renderer, and one
component test per panel covering the loaded, absent, mismatch and unindexed states.

Production artifacts are never copied into the repository. The fixtures carry only the fields a panel
reads.

---

## What this UI deliberately does not do

- It does not compute a Sharpe ratio, a drawdown, a cumulative return, a coverage total or any other
  statistic. The only arithmetic in the whole app is `*100` for a percentage note, a rounding for
  display, the float evaluation of a published rational used **solely** to place a point on a chart
  (`src/chart/values.ts`), and a difference between two timestamps for an elapsed time.
- It does not combine an account's segments, which is what U21 withholds.
- It does not aggregate across artifacts.
- It does not present an approximation as a value, a digest as a number, an absent source as a zero,
  an unknown process state as a running one, or an unsigned record as signed.
- It does not compile, parse to a tree, type-check or evaluate a candidate's DSL. It **tokenizes and
  displays** it.
- It does not write anything, anywhere, ever — not to the repository, not to the registry, and not
  outside its own temporary directory.
