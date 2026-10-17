/**
 * The PNL panel — the paper run's record (PD62).
 *
 * `reports/paper/paper_run.json` is the committed record the paper adapter writes: the frozen PB5
 * baseline rule set replayed over the validation window, day by day through the ledger engine, and
 * a measured cross-check against the frozen `reports/pb5/baselines.json`.
 *
 * The rendering rules are the console's (PD61):
 *
 *  - every cell is the record's key; the panel derives no statistic;
 *  - a value the record does not carry is stated as absent (with its reason when the record gives
 *    one), never as zero — the BTC comparator's `max_abs_diff` is `null` because the frozen
 *    artefact publishes a full-sample two-point return, not a daily series;
 *  - the chart plots the record's own `net_return` strings and the tooltip shows them verbatim;
 *  - the empty shortlist is stated on the panel, not buried: the run demonstrates the harness over
 *    the baselines and is **not evidence for the discovery**.
 */
import { useState } from "react";
import { asArray, asObject, asString, type JsonObject } from "../artifacts/types";
import {
  ArtifactSection,
  DataTable,
  KeyValue,
  KeyValueList,
  PanelShell,
  Section,
  StatTile,
} from "../components/Panel";
import { EncodedValue } from "../components/EncodedValue";
import { Verdict } from "../components/Status";
import { LineChart, type ChartSeries } from "../chart/LineChart";
import { numericValueOf } from "../chart/values";
import type { PaperSessionEntry, PaperSessionsPayload } from "../console/types";
import { useConsole } from "../console/useConsole";

function numberText(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return asString(value) ?? "—";
}

/** The record's own book order (`aiquant.phase1.paper_engine.BASELINE_ORDER`). */
const BOOKS = ["trend", "xsmom", "carry", "venue_benchmark", "btc_buy_and_hold", "cash"] as const;

export function PnlPanel() {
  return (
    <PanelShell
      title="Paper trading — the PNL record (PD62)"
      contract="The frozen PB5 baseline rule set replayed over the validation window (2024-01-01..2025-03-31) day by day through the crypto ledger engine, with the day-by-day PNL series, the drawdown, the turnover/positions summary and the measured cross-check against reports/pb5/baselines.json. Read-only from reports/paper/paper_run.json; the panel derives no statistic."
    >
      <PaperSessionsSection />
      <ArtifactSection
        id="paper_pnl"
        hint="Produced by `make paper` (the paper adapter). The run reads the complete tape and takes several minutes; until it lands the panel stays empty on purpose."
      >
        {(artifact) => {
          const record = asObject(artifact.body);
          if (record === null) {
            return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          }
          return <PnlBody record={record} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

/**
 * The operational paper sessions: read-only from `/console/paper/sessions`.
 *
 * Every cell is the session engine's own key (`state.json` / the last complete `events.jsonl`
 * row). A session is selectable; an absent endpoint, an absent sessions root, an empty root and a
 * malformed state each have their own honest state. Nothing here is derived, and the static
 * record below is untouched by this section.
 */
function PaperSessionsSection() {
  const sessions = useConsole<PaperSessionsPayload>("/paper/sessions");
  const [selected, setSelected] = useState<string | null>(null);
  const payload = sessions.data;
  const entries = payload?.sessions ?? [];
  const active = entries.find((entry) => entry.session_id === selected) ?? entries[0] ?? null;
  return (
    <Section
      title="Paper sessions"
      note="The operational session engine: data/reports/paper/sessions/<session_id>/, read by the console. A session advances one decision day at a time; every value below is the session's own state or its last complete day row."
    >
      {sessions.endpointMissing ? (
        <p className="state state--none">
          The console service does not answer <code>/console/paper/sessions</code>; the static record
          below is unaffected.
        </p>
      ) : null}
      {sessions.error !== null && !sessions.endpointMissing ? (
        <p className="state state--error">{sessions.error}</p>
      ) : null}
      {payload !== null && !payload.available ? (
        <p className="state state--none">
          No sessions directory is readable at <code>{payload.sessions_dir}</code> ({payload.reason ?? "reason not stated"}).
          Start one with <code>paper_cli --command start</code>; this is not a root with zero sessions.
        </p>
      ) : null}
      {payload !== null && payload.available && entries.length === 0 ? (
        <p className="state state--none">
          The sessions root <code>{payload.sessions_dir}</code> exists and holds no session. Start one
          with <code>paper_cli --command start --session-id S --attempt-id A</code>.
        </p>
      ) : null}
      {entries.length > 0 ? (
        <label className="field">
          <span className="field__label">Paper session</span>
          <select
            aria-label="Paper session"
            value={active?.session_id ?? ""}
            onChange={(event) => setSelected(event.target.value)}
          >
            {entries.map((entry) => (
              <option value={entry.session_id} key={entry.session_id}>
                {entry.session_id}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {active !== null ? <PaperSessionDetail entry={active} /> : null}
      {payload !== null && payload.warnings.length > 0 ? (
        <ul className="list">
          {payload.warnings.map((warning) => (
            <li key={warning}>
              <span className="chip chip--warn">warning</span> {warning}
            </li>
          ))}
        </ul>
      ) : null}
    </Section>
  );
}

function PaperSessionDetail({ entry }: { entry: PaperSessionEntry }) {
  if (!entry.ok) {
    return (
      <p className="state state--error">
        The session <code>{entry.session_id}</code> could not be read: {entry.state_error ?? "reason not stated"}.
      </p>
    );
  }
  const identity = entry.identity;
  const source = identity?.source ?? null;
  const last = entry.last_day;
  return (
    <>
      <div className="tiles">
        <StatTile label="Latest equity (USD)" value={numberText(entry.latest_equity_usd)} />
        <StatTile label="Cumulative PnL (USD)" value={numberText(entry.cumulative_pnl_usd)} />
        <StatTile
          label="Days"
          value={`${numberText(entry.days_done)} / ${numberText(entry.days_total)}`}
          note={`${numberText(entry.days_remaining)} remaining`}
        />
        <StatTile label="Last day" value={<code>{asString(last?.day) ?? "—"}</code>} />
      </div>
      <KeyValueList>
        <KeyValue label="Identity">
          {source === null
            ? "the session states no source"
            : source.kind === "baseline"
              ? `baseline ${source.baseline ?? "—"} (${source.book ?? "—"})`
              : `candidate ${source.attempt_id ?? "—"} (${source.family ?? "family not stated"})`}
        </KeyValue>
        <KeyValue label="Source label">{asString(source?.label) ?? "—"}</KeyValue>
        <KeyValue label="Canonical hash">
          <code title={asString(source?.canonical_hash) ?? undefined}>
            {asString(source?.canonical_hash) ?? "—"}
          </code>
        </KeyValue>
        <KeyValue label="Region">{asString(identity?.region) ?? "—"}</KeyValue>
        <KeyValue label="Window">
          <code>{asString(identity?.window?.start) ?? "—"}</code> ..{" "}
          <code>{asString(identity?.window?.end) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Reference">
          {identity?.reference === null || identity?.reference === undefined
            ? "the session states no reference"
            : `${identity.reference.kind ?? "—"} (${identity.reference.comparable ? "comparable" : "not comparable"})`}
        </KeyValue>
        <KeyValue label="Last day net return">
          <EncodedValue value={last?.daily_net_return ?? entry.daily_net_return} percent />
        </KeyValue>
        <KeyValue label="Last day equity">
          <EncodedValue value={last?.equity_usd ?? null} />
        </KeyValue>
        <KeyValue label="Code commit">
          <code>{asString(identity?.code_commit) ?? "—"}</code>
        </KeyValue>
      </KeyValueList>
      {identity?.reference?.reason !== null && identity?.reference?.reason !== undefined ? (
        <p className="section__note">{identity.reference.reason}</p>
      ) : null}
      <details className="account">
        <summary className="account__summary">
          <span className="account__factor">last day</span>
          <span className="value__note">
            {asString(last?.day) ?? "no committed day"} — the session&apos;s own row
          </span>
        </summary>
        <pre className="prose">{JSON.stringify(last ?? null, null, 1)}</pre>
      </details>
    </>
  );
}

function PnlBody({ record }: { record: JsonObject }) {
  const statements = asObject(record.statements);
  const window = asObject(record.window);
  const identity = asObject(record.identity);
  const subject = asObject(record.subject);
  const shortlist = asObject(subject?.shortlist);
  const books = asObject(record.books);
  const cross = asObject(record.cross_check);
  const perBaseline = asObject(cross?.per_baseline);
  const detail = asObject(record.detail);
  const limitations = asArray(record.limitations) ?? [];

  return (
    <>
      <Section
        title="What this run is — and what it is not"
        note="The record's own statements, verbatim. The shortlist was empty when the run was built."
      >
        <div className="notice notice--warn">
          <span className="notice__flag">
            {asString(record.status) ?? "status not stated"}
          </span>
        </div>
        {statements === null ? (
          <p className="state state--none">The record states no <code>statements</code> block.</p>
        ) : (
          <KeyValueList>
            {Object.entries(statements).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                <span className="prose">{asString(value) ?? ""}</span>
              </KeyValue>
            ))}
          </KeyValueList>
        )}
      </Section>

      <Section title="Window" note="window — the frozen partition leaves, read from specs/search_spec.yaml.">
        {window === null ? (
          <p className="state state--none">The record states no <code>window</code>.</p>
        ) : (
          <>
            <div className="tiles">
              <StatTile label="Start" value={<code>{asString(window.start) ?? "—"}</code>} />
              <StatTile label="End" value={<code>{asString(window.end) ?? "—"}</code>} />
              <StatTile label="Decision days" value={numberText(window.decision_days)} />
              <StatTile label="Holdout starts" value={<code>{asString(window.holdout_start) ?? "—"}</code>} />
            </div>
            <KeyValueList>
              <KeyValue label="Validation region">
                <code>{asString(window.validation_start) ?? "—"}</code> ..{" "}
                <code>{asString(window.validation_end) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="Inside the validation region">
                <Verdict value={window.inside_validation_region === true ? "pass" : "fail"} />
              </KeyValue>
              <KeyValue label="Strictly before the holdout">
                <Verdict value={window.strictly_before_holdout === true ? "pass" : "fail"} />
              </KeyValue>
              <KeyValue label="Source">{asString(window.source)}</KeyValue>
            </KeyValueList>
          </>
        )}
      </Section>

      <Section
        title="Identity — the rule set, the tape and the seal"
        note="identity — the record's own pins. Every value is the record's; the panel links nothing and computes nothing."
      >
        <IdentityBlock identity={identity} codeCommit={asString(record.code_commit)} />
      </Section>

      <Section
        title="The rule set"
        note="subject.baseline_rule_set and subject.candidates_not_replayable — why the frozen baselines are the subject."
      >
        <RuleSetBlock subject={subject} />
      </Section>

      <Section title="The shortlist" note="subject.shortlist — the P3 freeze the run lands on.">
        {shortlist === null ? (
          <p className="state state--none">The record states no <code>subject.shortlist</code>.</p>
        ) : (
          <>
            <div className="tiles">
              <StatTile
                label="Shortlist"
                value={
                  asString(shortlist.status) === "empty" ? (
                    <span className="chip chip--neutral">empty</span>
                  ) : (
                    <Verdict value={asString(shortlist.status) ?? "unknown"} />
                  )
                }
                note="empty: no candidate reached frozen_for_validation"
              />
              <StatTile label="Freeze id" value={<code>{asString(shortlist.freeze_id) ?? "—"}</code>} />
              <StatTile label="Frozen selection" value={String((asArray(shortlist.frozen_selection) ?? []).length)} />
            </div>
            <KeyValueList>
              <KeyValue label="Freeze artifact">
                <code>{asString(shortlist.path) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="SHA-256">
                <code>{asString(shortlist.sha256) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="Reason">{asString(shortlist.reason) ?? "—"}</KeyValue>
              <KeyValue label="Holdout">
                <code>{JSON.stringify(shortlist.holdout ?? null)}</code>
              </KeyValue>
            </KeyValueList>
          </>
        )}
      </Section>

      <BooksBlock books={books} />

      {books !== null ? <DailyChart books={books} /> : null}

      <Section
        title="Cross-check against reports/pb5/baselines.json"
        note="cross_check.per_baseline — the measured difference between the paper series and the frozen artefact, day by day. Never an assumed identity."
      >
        {cross === null || perBaseline === null ? (
          <p className="state state--none">The record states no <code>cross_check.per_baseline</code>.</p>
        ) : (
          <>
            <p className="section__note">{asString(cross.policy)}</p>
            <p className="section__note">
              <strong>Start state.</strong> {asString(cross.start_state) ?? "not stated"}
            </p>
            <DataTable
              columns={[
                "Book",
                "Comparable",
                "Days",
                "Missing",
                "Max abs diff",
                "Mean abs diff",
                "Sum diff",
                "Zero",
              ]}
              rows={BOOKS.map((name) => {
                const row = asObject(perBaseline[name]) ?? {};
                return [
                  <code key="n">{name}</code>,
                  row.comparable === true ? "yes" : "no",
                  numberText(row.days_compared),
                  numberText(row.days_missing),
                  row.comparable === true ? (
                    <EncodedValue key="mx" value={row.max_abs_diff} percent />
                  ) : (
                    <span key="mx" className="value--absent">
                      not compared
                    </span>
                  ),
                  row.comparable === true ? (
                    <EncodedValue key="mn" value={row.mean_abs_diff} percent />
                  ) : (
                    <span key="mn" className="value--absent">
                      —
                    </span>
                  ),
                  row.comparable === true ? (
                    <EncodedValue key="sm" value={row.sum_diff} percent />
                  ) : (
                    <span key="sm" className="value--absent">
                      —
                    </span>
                  ),
                  row.difference_zero === null || row.difference_zero === undefined ? (
                    <span key="z" className="value--absent">
                      not defined
                    </span>
                  ) : row.difference_zero === true ? (
                    <span key="z" className="chip chip--pass">
                      exactly zero
                    </span>
                  ) : (
                    <span key="z" className="chip chip--neutral">
                      measured difference
                    </span>
                  ),
                ];
              })}
            />
            <CrossCheckReasons perBaseline={perBaseline} />
          </>
        )}
      </Section>

      <Section title="Detail and sizes" note="detail — the gitignored file the committed record pins.">
        {detail === null ? (
          <p className="state state--none">The record states no <code>detail</code> block.</p>
        ) : (
          <KeyValueList>
            <KeyValue label="Detail file">
              <code>{asString(detail.path) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="SHA-256">
              <code title={asString(detail.sha256) ?? undefined}>{asString(detail.sha256) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="Rows">{numberText(detail.rows)}</KeyValue>
            <KeyValue label="Bytes">{numberText(detail.bytes)}</KeyValue>
            <KeyValue label="Content">{asString(detail.content)}</KeyValue>
            <KeyValue label="Note">{asString(detail.note)}</KeyValue>
          </KeyValueList>
        )}
      </Section>

      <Section title="Limitations the record carries" note="The record's own limitations list.">
        <ul className="list">
          {limitations.map((limitation, index) => (
            // eslint-disable-next-line react/no-array-index-key
            <li key={index}>{asString(limitation) ?? ""}</li>
          ))}
        </ul>
      </Section>
    </>
  );
}

function RuleSetBlock({ subject }: { subject: JsonObject | null }) {
  const ruleSet = asArray(subject?.baseline_rule_set) ?? [];
  const replay = asObject(subject?.candidates_not_replayable);
  return (
    <>
      {ruleSet.length === 0 ? (
        <p className="state state--none">The record states no <code>subject.baseline_rule_set</code>.</p>
      ) : (
        <DataTable
          columns={["Book", "Label", "Module"]}
          rows={ruleSet.map((entry) => {
            const row = asObject(entry) ?? {};
            return [
              <code key="n">{asString(row.name) ?? "—"}</code>,
              asString(row.label) ?? "—",
              <code key="m">{asString(row.module) ?? "—"}</code>,
            ];
          })}
        />
      )}
      {replay !== null ? (
        <KeyValueList>
          <KeyValue label="Candidates not replayable">
            <span className="prose">{asString(replay.statement) ?? ""}</span>
          </KeyValue>
          <KeyValue label="Owed improvement">
            <span className="prose">{asString(replay.owed_improvement) ?? ""}</span>
          </KeyValue>
        </KeyValueList>
      ) : null}
    </>
  );
}

function IdentityBlock({ identity, codeCommit }: { identity: JsonObject | null; codeCommit: string | null }) {
  if (identity === null) {
    return <p className="state state--none">The record states no <code>identity</code>.</p>;
  }
  const tape = asObject(identity.tape);
  const ruleSet = asObject(identity.rule_set);
  const cost = asObject(identity.cost_model);
  const seal = asObject(identity.seal);
  const complete = asObject(tape?.complete_tape);
  const pb5 = asObject(tape?.pb5_inputs_manifest);
  const crypto = asObject(ruleSet?.crypto_spec);
  const search = asObject(ruleSet?.search_spec);
  const frozen = asObject(ruleSet?.frozen_artefact);
  const loaded = asObject(tape?.loaded);
  const projection = asObject(tape?.projection);
  return (
    <>
      <KeyValueList>
        <KeyValue label="Complete tape">
          <code title={asString(complete?.sha256) ?? undefined}>{asString(complete?.sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="World hash">
          <code>{asString(tape?.world_hash) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="PB5 inputs manifest">
          <code>{asString(pb5?.sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Loaded rows">
          <code>{JSON.stringify(loaded ?? null)}</code>
        </KeyValue>
        <KeyValue label="Holdout boundary">
          {`${numberText(projection?.entries_at_or_after_holdout_excluded)} entries excluded at/after the holdout; ${numberText(projection?.loaded_rows_at_or_after_holdout)} loaded rows reach it`}
        </KeyValue>
        <KeyValue label="Crypto spec">
          <code>{asString(crypto?.status) ?? "—"}</code> <code>{asString(crypto?.sha256) ?? ""}</code>
        </KeyValue>
        <KeyValue label="Search spec">
          <code>{asString(search?.status) ?? "—"}</code> <code>{asString(search?.sha256) ?? ""}</code>
        </KeyValue>
        <KeyValue label="Frozen baselines">
          <code>{asString(frozen?.sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Freeze manifest">
          <code>{asString(frozen?.freeze_manifest_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Cost model">
          {asString(cost?.label) ?? "—"} · {asString(cost?.total_bp_per_side) ?? "—"} bp/side ·{" "}
          {asString(cost?.decision_scenario) ?? "—"}
        </KeyValue>
        <KeyValue label="Precision">{asString(ruleSet?.precision) ?? "—"}</KeyValue>
        <KeyValue label="Code commit">
          <code>{codeCommit ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Source digest">
          <code>{asString(identity.source_digest) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Holdout seal">
          <Verdict value={asString(seal?.status) ?? "unknown"} /> receipts{" "}
          {numberText(seal?.receipt_count)} · events {numberText(seal?.event_count)}
        </KeyValue>
      </KeyValueList>
    </>
  );
}

function BooksBlock({ books }: { books: JsonObject | null }) {
  if (books === null) {
    return (
      <Section title="Books">
        <p className="state state--none">The record states no <code>books</code>.</p>
      </Section>
    );
  }
  return (
    <Section
      title="The books — PNL, drawdown, turnover and positions"
      note="books.<name> — the record's own summaries. The daily series is in the chart below and in the record."
    >
      <DataTable
        columns={[
          "Book",
          "Cumulative net",
          "Cumulative gross",
          "Max drawdown",
          "Drawdown window",
          "Turnover (total)",
          "Max gross exposure",
          "Events",
          "Identity",
        ]}
        rows={BOOKS.map((name) => {
          const book = asObject(books[name]) ?? {};
          const drawdown = asObject(book.drawdown) ?? {};
          const turnover = asObject(book.turnover) ?? {};
          const positions = asObject(book.positions) ?? {};
          const events = asObject(book.events) ?? {};
          const identity = asObject(book.identity) ?? {};
          return [
            <code key="n">{name}</code>,
            <EncodedValue key="cn" value={book.cumulative_net_return} percent />,
            <EncodedValue key="cg" value={book.cumulative_gross_return} percent />,
            <EncodedValue key="dd" value={drawdown.max_drawdown} percent />,
            <span key="dw">
              {asString(drawdown.start) ?? "—"} → {asString(drawdown.end) ?? "—"}
              {asString(drawdown.duration_days) !== null ? (
                <span className="value__note"> {asString(drawdown.duration_days)} days</span>
              ) : null}
            </span>,
            <EncodedValue key="to" value={turnover.total_turnover_ratio} percent />,
            <EncodedValue key="ge" value={positions.max_gross_exposure} percent />,
            numberText(events.events),
            identity.identity_passed === true ? (
              <span key="id" className="chip chip--pass">
                passed
              </span>
            ) : (
              <span key="id" className="chip chip--fail">
                failed / not stated
              </span>
            ),
          ];
        })}
      />
      {BOOKS.map((name) => (
        <BookDetail key={name} name={name} book={asObject(books[name])} />
      ))}
    </Section>
  );
}

function BookDetail({ name, book }: { name: string; book: JsonObject | null }) {
  if (book === null) return null;
  const identity = asObject(book.identity) ?? {};
  const events = asObject(book.events) ?? {};
  const turnover = asObject(book.turnover) ?? {};
  const positions = asObject(book.positions) ?? {};
  const drawdown = asObject(book.drawdown) ?? {};
  const skipped = asArray(book.funding_skipped) ?? [];
  const terminations = asArray(book.terminations) ?? [];
  const fallbacks = asArray(book.marks_fallback) ?? [];
  return (
    <details className="account">
      <summary className="account__summary">
        <span className="account__factor">{name}</span>
        <span className="account__equity">{asString(book.label) ?? ""}</span>
        <span className="value__note">{asString(book.start_state) ?? ""}</span>
      </summary>
      <KeyValueList>
        <KeyValue label="Denominator">
          <EncodedValue value={book.denominator_usd} />
        </KeyValue>
        <KeyValue label="Drawdown definition">{asString(drawdown.definition)}</KeyValue>
        <KeyValue label="Turnover definition">{asString(turnover.definition)}</KeyValue>
        <KeyValue label="Days traded">{numberText(turnover.days_traded)}</KeyValue>
        <KeyValue label="Mean daily turnover">
          <EncodedValue value={turnover.mean_daily_turnover_ratio} percent />
        </KeyValue>
        <KeyValue label="Mean / max gross exposure">
          <EncodedValue value={positions.mean_gross_exposure} percent /> ·{" "}
          <EncodedValue value={positions.max_gross_exposure} percent />
        </KeyValue>
        <KeyValue label="Mean / max positions">
          {numberText(positions.mean_positions_count)} · {numberText(positions.max_positions_count)}
        </KeyValue>
        <KeyValue label="Events">
          <code>{JSON.stringify(events)}</code>
        </KeyValue>
        <KeyValue label="Identity residual (max absolute)">
          <EncodedValue value={identity.max_abs_residual_usd} /> USD · tolerance{" "}
          <EncodedValue value={identity.tolerance_usd} /> USD · events checked{" "}
          {numberText(identity.events_checked)}
        </KeyValue>
      </KeyValueList>
      {skipped.length > 0 ? (
        <p className="section__note">
          {skipped.length} funding settlement(s) skipped because a held instrument's settlement row
          is absent (reason recorded; never a zero).
        </p>
      ) : null}
      {terminations.length > 0 ? (
        <p className="section__note">
          {terminations.length} termination(s): the position was closed at the last observed close
          (D52/D55), no cost.
        </p>
      ) : null}
      {fallbacks.length > 0 ? (
        <p className="section__note">
          {fallbacks.length} mark(s) used the last observed daily close instead of the venue mark
          tape (a valuation read only; the provenance is in the record).
        </p>
      ) : null}
    </details>
  );
}

function DailyChart({ books }: { books: JsonObject }) {
  const series: ChartSeries[] = [];
  for (const name of BOOKS) {
    const book = asObject(books[name]);
    if (book === null) continue;
    const days = asArray(book.daily);
    if (days === null || days.length === 0) continue;
    const points = days
      .map((entry) => {
        const row = asObject(entry);
        if (row === null) return null;
        const y = numericValueOf(row.net_return);
        const x = asString(row.day);
        if (y === null || x === null) return null;
        return {
          x,
          y,
          label: asString(row.net_return) ?? String(row.net_return),
        };
      })
      .filter((point): point is NonNullable<typeof point> => point !== null);
    if (points.length > 0) series.push({ id: name, label: name, points });
  }
  if (series.length === 0) {
    return (
      <Section title="Per-day series">
        <p className="state state--none">The record publishes no plottable daily net-return series.</p>
      </Section>
    );
  }
  return (
    <Section
      title="Per-day series"
      note="books.<name>.daily[].net_return — the record's own daily net returns, plotted in the record's order. The tooltip shows the published string, never a re-derived value."
    >
      <LineChart
        title="Daily net account returns"
        series={series}
        xCaption="decision day"
        yCaption="daily net account return"
        provenance="reports/paper/paper_run.json → books.<name>.daily[].net_return"
      />
    </Section>
  );
}

function CrossCheckReasons({ perBaseline }: { perBaseline: JsonObject }) {
  return (
    <>
      {BOOKS.map((name) => {
        const row = asObject(perBaseline[name]);
        if (row === null) return null;
        return (
          <details className="account" key={name}>
            <summary className="account__summary">
              <span className="account__factor">{name}</span>
              <span className="value__note">
                {row.comparable === true
                  ? `${numberText(row.days_compared)} day(s) compared`
                  : "not day-comparable"}
              </span>
            </summary>
            <KeyValueList>
              <KeyValue label="Reason">
                <span className="prose">{asString(row.reason) ?? ""}</span>
              </KeyValue>
              {asString(row.note) !== null ? (
                <KeyValue label="Note">
                  <span className="prose">{asString(row.note)}</span>
                </KeyValue>
              ) : null}
              {row.comparable === true ? (
                <>
                  <KeyValue label="First-30-day mean abs diff">
                    <EncodedValue value={row.first_30_mean_abs_diff} percent />
                  </KeyValue>
                  <KeyValue label="Last-30-day mean abs diff">
                    <EncodedValue value={row.last_30_mean_abs_diff} percent />
                  </KeyValue>
                  <KeyValue label="Cumulative paper">
                    <EncodedValue value={row.cumulative_paper_net_return} percent />
                  </KeyValue>
                  <KeyValue label="Cumulative frozen">
                    <EncodedValue value={row.cumulative_frozen_net_return} percent />
                  </KeyValue>
                </>
              ) : (
                <KeyValue label="Cumulative paper (this window's two-point return)">
                  <EncodedValue value={row.cumulative_paper_net_return} percent />
                  <span className="value__note">
                    {" "}
                    frozen full-sample value: {asString(row.cumulative_frozen_net_return) ?? "—"}
                  </span>
                </KeyValue>
              )}
            </KeyValueList>
          </details>
        );
      })}
    </>
  );
}
