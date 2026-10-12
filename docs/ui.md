# AIQuant UI v1 — a read-only dashboard over the committed artifacts

The UI is the programme's viewer, not a second source of truth. Its binding contract is
**PD61** (`docs/plan_phase1.md`):

> the UI is a read-only view over committed artifacts (registry, campaign records, evaluation
> packets, the Gate C record, the holdout receipt, PNL after paper trading). It invents no
> number and recalculates no statistic; every panel cites the artifact + digest it renders.

Everything below is a consequence of that sentence. Where an artifact is absent the UI says so
rather than showing a zero; where an artifact publishes only a digest the UI shows the digest
rather than a value; and where a statistic is withheld (U21) the UI withholds it too.

Later phases will add the holdout receipt and the paper-trading PNL as further panels over
their records (PD62). The structure below is built to take them.

---

## Running it

```bash
cd ui
npm install          # pinned exact versions + committed package-lock.json
npm run index        # regenerate the digest index (see below)
npm run dev          # http://127.0.0.1:5173
```

`npm run index` is only needed when the artifacts on disk have changed or appeared since the
committed index was generated. The app runs fine without it: artifacts the index does not know
about render as **not indexed** rather than as verified, and the Programme panel shows which
artifacts the index currently records.

Other commands:

| Command | What it does |
|---|---|
| `npm run build` | type-check (`tsc --noEmit`) then build the static bundle into `ui/dist/` |
| `npm run preview` | serve the built bundle **with the same artifact middleware** (`vite preview`) |
| `npm test` | vitest, 17 files / 214 tests |
| `npm run typecheck` | the app project and the worker project, both strict |
| `npm run index` | regenerate `src/generated/artifact-index.json` |
| `make ui` | install and build in one step from the repository root |

The dev server binds to `127.0.0.1` by default. It serves the repository's report directory, so
exposing it on a wider interface would expose those files too.

---

## The read-only guarantee

There is no write path. Not "the UI does not write" — there is no code that could:

- **The server** (`ui/scripts/artifact-server.mjs`) answers `GET` and `HEAD` only; every other
  method gets `405`. It serves a closed allow-list of two roots (`reports/`, `data/reports/`)
  and a closed allow-list of extensions. Traversal, absolute paths, backslashes, NUL bytes and
  bad percent-encoding are refused before the filesystem is touched, and symlinks that resolve
  outside the allowed roots are refused after it. Directory requests get a `404`, never a
  listing. Every refusal is the same uniform `404`, so nothing is revealed by probing.
- **The client** (`ui/src/artifacts/read.ts`) issues `GET` with `cache: "no-store"`,
  `credentials: "omit"` and `redirect: "error"`. That function is the only place in the app
  that calls `fetch`. There is no CDN, no analytics, no external font, no telemetry, and no
  credential of any kind. `ui/index.html` pins a Content-Security-Policy that allows only
  same-origin resources.
- **The index generator** (`ui/scripts/artifact-index.mjs`) opens artifacts for reading and
  writes exactly one file, the generated index under `ui/src/generated/`.

`reports/` holds the committed aggregates. `data/reports/` holds the gitignored detail
artifacts (for example the PB5 `baselines_detail.jsonl.gz`), which exist only in a checkout
that has run the pipeline.

### Pointing the UI at a different checkout

The artifact base path is configurable and defaults to `/artifacts`:

```bash
VITE_ARTIFACT_BASE=http://127.0.0.1:8080/artifacts npm run dev
```

Nothing else is configurable, and nothing else needs to be. The generator resolves the
repository root from its own file location, never from `process.cwd()` and never from a
machine-specific literal, so no absolute path is ever committed.

---

## Digests: how a panel earns the word "verified"

None of the committed JSON records embeds its own file digest. They carry their *inputs'*
digests — `source_manifest.code_source_sha256`, `header.spec_file_sha256`,
`daily_series_sha256` — but never a hash of themselves, and Gate A's
`determinism.regeneration_sha256` is explicitly the digest of the record *excluding* its own
determinism block. So the digest a panel cites has to come from somewhere we control.

`npm run index` walks `ui/artifacts.manifest.json`, hashes each file's **bytes** and writes
`ui/src/generated/artifact-index.json`. At runtime the browser fetches the artifact, hashes the
bytes it actually received with Web Crypto, and compares. Hashing a parsed object would prove
nothing: a truncated file can still parse.

Every panel section shows the path, the badge and the digest. Four states, and the difference
between them is the point:

| Badge | Meaning |
|---|---|
| **digest verified** | the bytes on screen hash to the digest the index recorded |
| **DIGEST MISMATCH** | they do not. The body still renders, under a banner saying it is unverified |
| **digest unavailable** | nothing was served, so there is nothing to hash |
| **not indexed** | bytes arrived but no digest was ever recorded for that path — this is **not** "verified" |

The mismatch state is not theoretical. Building this UI, a worker-response correlation bug
delivered one runner artifact's bytes under another's heading; the badge caught it, and the fix
is guarded by `src/artifacts/worker-client.test.ts`.

---

## The panels

Each panel renders only what its artifact states. Layout is the only transformation; there is
no aggregation across artifacts, no recomputed statistic, and no derived series.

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

Neither record exists yet. Gate C's own README sets the rule this panel follows — *"a failed or
missing gate is reported, never faked"* — so each renders the record's rows and verdicts when
present and a clean empty state when not.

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
| Artifact not produced yet | "Not produced yet", the path, and why it may legitimately be missing. No zero, no placeholder, no skeleton that could be mistaken for data |
| Digest mismatch | The body, under a red banner naming both digests and saying it is unverified |
| Served but not in the index | The body, with a **not indexed** badge and a hint to run `npm run index` |
| Malformed JSON | A parse error naming the file — never an empty object standing in for it |
| A field the record does not state | "The record states no …", or a dash. Never a zero |
| A value with no numeric form | "digest only — exact value not published" |
| An approximate reading | The decimal with a `≈N s.f.` chip |
| A large artifact | Fetched only when its panel is opened, then read in a Web Worker. The PB2 audit is 6.9 MiB and the PB5 report is expected at 13–24 MiB |

The Web Worker is why concurrent reads carry a correlation id
(`src/artifacts/protocol.ts`): one worker serves every panel, and a panel mounting several
artifacts has several requests in flight at once. An uncorrelated answer is delivered to the
wrong caller — which is exactly the bug the digest badge caught, now guarded by tests.

---

## Tests

`npm test` — vitest + `@testing-library/react` in jsdom, 214 tests over 17 files.

- **The index generator** — the digest is of the file's bytes (same JSON, different whitespace,
  different digest); absence is recorded, not raised; a directory is not a zero-byte artifact;
  no machine path reaches the index; the manifest is validated.
- **The path rules** — a table of refusals: traversal, absolute paths, dot and empty segments,
  backslashes, NUL bytes, percent-encoded traversal, root-prefix lookalikes, disallowed
  extensions, symlink escapes.
- **The middleware** — against a real HTTP server: GET/HEAD only, `405` with `Allow` for
  everything else, uniform `404`s, no directory listing, `no-store`, and the gitignored root.
- **The digest verifier** — real hashing against the published SHA-256 of `""` and `"abc"`;
  verified / mismatch / unavailable, and `unindexed` never reported as verified.
- **The read path** — a stubbed `fetch` only: the digest is of the received bytes, `404` maps
  to absent, malformed JSON is an error, `no-store`/`omit`/`error` are requested.
- **The worker client** — responses delivered out of order reach the right caller.
- **The formatters** — including the exact-fraction cases, where a formatter must return `null`
  rather than fabricate a decimal, and the carry cases (`1.005 → 1.01`, `9.999 → 10.00`).
- **The encoded-number renderer** — every form, and the exactness signals.
- **One component test per panel** — against small synthetic documents that follow the real
  schemas, covering the loaded, absent, mismatch and unindexed states.

Production artifacts are never copied into the repository. The fixtures in `src/test/fixtures.ts`
carry only the fields a panel reads.

---

## What this UI deliberately does not do

- It does not compute a Sharpe ratio, a drawdown, a cumulative return, a coverage total or any
  other statistic. The only arithmetic in the whole app is `*100` for a percentage note, a
  rounding for display, and the float evaluation of a published rational used **solely** to
  place a point on a chart (`src/chart/values.ts`) — never to display.
- It does not combine an account's segments, which is what U21 withholds.
- It does not aggregate across artifacts.
- It does not present an approximation as a value, a digest as a number, an absent artifact as
  a zero, or an unsigned record as signed.
- It does not write anything, anywhere, ever.
