/**
 * Panel 5 — Crypto universe (PB2).
 *
 * Renders `reports/pb2/universe.json` (7.3 MiB, 1,051 instruments, 2,376 decisions).
 *
 * The three big arrays are paged rather than printed whole — 1051 + 1051 + 2376 rows in the
 * DOM would make the page unusable, and paging is presentation, not calculation. Nothing here
 * is summed: the artifact already publishes its own counts (`header.dataset`,
 * `contract_family_counts`), and those are the numbers on screen. A total this UI worked out
 * would be a number the artifact never stated.
 */
import { useState, type ReactNode } from "react";
import { asArray, asObject, asString, get, type JsonObject, type JsonValue } from "../artifacts/types";
import { ArtifactSection, DataTable, KeyValue, KeyValueList, PanelShell, Section, StatTile } from "../components/Panel";
import { Verdict } from "../components/Status";
import { formatCount } from "../format/datetime";

const PAGE = 25;

export function Pb2Panel() {
  return (
    <PanelShell
      title="Crypto universe (PB2)"
      contract="The historical Binance USD-M universe: counts, coverage, and the per-decision eligibility ledger. Rendered from reports/pb2/universe.json."
    >
      <ArtifactSection
        id="pb2_universe"
        hint="Produced by `make crypto-audit`. The per-instrument membership log is gitignored; its digest and row count are published inside this artifact."
      >
        {(artifact) => {
          const report = asObject(artifact.body);
          if (report === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <Pb2Body report={report} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

function Pb2Body({ report }: { report: JsonObject }) {
  const header = asObject(report.header);
  const dataset = asObject(header?.dataset);
  const spec = asObject(header?.spec);
  const contractFamily = asObject(report.contract_family_counts);
  const instruments = asArray(report.instruments) ?? [];
  const coverage = asArray(report.coverage) ?? [];
  const perDecision = asArray(report.per_decision) ?? [];
  const definitions = asObject(report.definitions);
  const limitations = asArray(report.limitations) ?? [];
  const bias = asObject(report.bias_diagnostic);

  return (
    <>
      <div className="tiles">
        <StatTile label="Instruments" value={formatCount(numOrNull(dataset?.instruments))} note="header.dataset" />
        <StatTile label="Decisions" value={formatCount(numOrNull(dataset?.decisions))} note="header.dataset" />
        <StatTile label="First decision day" value={<code>{asString(dataset?.first_decision_day) ?? "—"}</code>} />
        <StatTile label="Last decision day" value={<code>{asString(dataset?.last_decision_day) ?? "—"}</code>} />
      </div>

      <Section title="Contract families" note="contract_family_counts — the artifact's own tally.">
        <div className="tiles">
          {Object.entries(asObject(contractFamily?.instruments) ?? {}).map(([family, count]) => (
            <StatTile key={family} label={family} value={formatCount(numOrNull(count))} />
          ))}
        </div>
        <KeyValueList>
          <KeyValue label="Excluded by reason">
            <code>{JSON.stringify(asObject(contractFamily?.excluded_by_reason))}</code>
          </KeyValue>
          <KeyValue label="Rule">{asString(contractFamily?.rule)}</KeyValue>
        </KeyValueList>
      </Section>

      <Section title="Inputs and provenance">
        <KeyValueList>
          <KeyValue label="Spec">
            <code>{asString(spec?.status) ?? "—"}</code> <code>{asString(spec?.path) ?? "—"}</code>{" "}
            <code title={asString(spec?.sha256) ?? undefined}>{abbrev(asString(spec?.sha256))}</code>
          </KeyValue>
          {Object.entries(asObject(header?.inputs) ?? {}).map(([key, value]) => (
            <KeyValue label={key} key={key}>
              {typeof value === "string" && value.length === 64 ? (
                <code title={value}>{abbrev(value)}</code>
              ) : (
                <span className="prose">{String(value)}</span>
              )}
            </KeyValue>
          ))}
          <KeyValue label="Membership log">
            <code>{asString(get(dataset, "membership_log.file")) ?? "—"}</code> ·{" "}
            {formatCount(numOrNull(get(dataset, "membership_log.rows")))} rows ·{" "}
            <code title={asString(get(dataset, "membership_log.sha256")) ?? undefined}>
              {abbrev(asString(get(dataset, "membership_log.sha256")))}
            </code>
            <span className="value__note"> in {asString(get(dataset, "membership_log.default_directory")) ?? "—"} (gitignored)</span>
          </KeyValue>
        </KeyValueList>
      </Section>

      <Section title="Eligibility parameters" note="header.parameters — the frozen screening rules.">
        <KeyValueList>
          {flatten(asObject(header?.parameters)).map(([key, value]) => (
            <KeyValue label={key} key={key}>
              <code>{typeof value === "string" ? value : JSON.stringify(value)}</code>
            </KeyValue>
          ))}
        </KeyValueList>
      </Section>

      <Section title="Bias diagnostic" note="Reported as a diagnostic only — never a basis for selection.">
        {bias === null ? (
          <p className="state state--none">The artifact states no bias diagnostic.</p>
        ) : (
          <>
            <div className="notice notice--withheld">
              <div className="notice__row">
                <code className="notice__code">{asString(bias.label) ?? "diagnostic_only"}</code>
                <span className="notice__flag">headline universe: {asString(bias.headline_universe) ?? "—"}</span>
              </div>
              <p className="notice__reason">{asString(bias.statement)}</p>
            </div>
            <KeyValueList>
              <KeyValue label="Survivor basis">{asString(bias.survivor_basis)}</KeyValue>
              <KeyValue label="Metadata tiers">
                <code>{JSON.stringify(asObject(bias.metadata_tiers))}</code>
              </KeyValue>
            </KeyValueList>
          </>
        )}
      </Section>

      <PagedTable
        title="Universe table (instruments)"
        note="One row per instrument, as published."
        columns={[
          "Instrument",
          "Symbol",
          "Contract family",
          "Archive family",
          "Status",
          "Metadata source",
          "Onboard (UTC)",
          "Tick / lot / min notional",
        ]}
        rows={instruments.map((item) => {
          const object = asObject(item) ?? {};
          return [
            <code key="id">{asString(object.instrument_id) ?? "—"}</code>,
            asString(object.symbol) ?? "—",
            asString(object.contract_family) ?? "—",
            asString(object.archive_family) ?? "—",
            object.status === null ? <span key="s" className="value--absent">null</span> : <Verdict key="s" value={object.status} />,
            asString(object.metadata_source) ?? "—",
            asString(object.onboard_date_utc) ?? "—",
            <code key="t">
              {asString(object.tick_size) ?? "—"} / {asString(object.lot_step) ?? "—"} /{" "}
              {asString(object.min_notional) ?? "—"}
            </code>,
          ];
        })}
      />

      <PagedTable
        title="Coverage (source-by-instrument)"
        note="Per-instrument feed coverage. The artifact publishes no total, and this panel does not compute one."
        columns={["Instrument", "First period", "Last period", "Rows", "Usable days", "Unusable days", "Klines", "Marks", "Funding", "Absent days by reason"]}
        rows={coverage.map((item) => {
          const object = asObject(item) ?? {};
          return [
            <code key="id">{asString(object.instrument_id) ?? "—"}</code>,
            asString(object.first_period) ?? "—",
            asString(object.last_period) ?? "—",
            formatCount(numOrNull(object.rows)),
            formatCount(numOrNull(object.usable_days)),
            formatCount(numOrNull(object.unusable_days)),
            boolChip(object.klines, numOrNull(object.klines_files)),
            boolChip(object.marks, numOrNull(object.mark_files)),
            boolChip(object.funding, numOrNull(object.funding_files)),
            <code key="a">{JSON.stringify(asObject(object.absent_days_by_reason))}</code>,
          ];
        })}
      />

      <PagedTable
        title="Per decision"
        note="The eligibility ledger, one row per decision day. `turnover` is null on the first decision."
        columns={["Decision day", "Screened", "Eligible", "Excluded", "Pre-cut", "Cut", "Not computable", "Excluded notional (USD)", "Rank turnover", "Benchmark"]}
        rows={perDecision.map((item) => {
          const object = asObject(item) ?? {};
          const counts = asObject(object.counts);
          const turnover = asObject(object.turnover);
          const benchmark = asObject(object.benchmark);
          return [
            <code key="d">{asString(object.decision_day) ?? "—"}</code>,
            formatCount(numOrNull(counts?.instruments_screened)),
            formatCount(numOrNull(counts?.eligible)),
            formatCount(numOrNull(counts?.excluded)),
            formatCount(numOrNull(counts?.candidates_passing_every_condition_before_the_top_50_cut)),
            formatCount(numOrNull(counts?.excluded_by_the_top_50_cut)),
            formatCount(numOrNull(counts?.not_computable_median_count)),
            <code key="n">{asString(get(object, "excluded_notional.value_usd")) ?? "—"}</code>,
            turnover === null ? <span key="t" className="value--absent">null</span> : <code key="t">{asString(turnover.rank_turnover) ?? "—"}</code>,
            <Verdict key="b" value={benchmark?.status} />,
          ];
        })}
      />

      {definitions !== null ? (
        <Section title="Definitions">
          <KeyValueList>
            {Object.entries(definitions).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                <span className="prose">{asString(value) ?? JSON.stringify(value)}</span>
              </KeyValue>
            ))}
          </KeyValueList>
        </Section>
      ) : null}

      {limitations.length > 0 ? (
        <Section title="Limitations stated by the artifact">
          <ol className="prose-list">
            {limitations.map((item, index) => (
              // eslint-disable-next-line react/no-array-index-key
              <li key={index}>{asString(item)}</li>
            ))}
          </ol>
        </Section>
      ) : null}
    </>
  );
}

function PagedTable({
  title,
  note,
  columns,
  rows,
}: {
  title: string;
  note?: string;
  columns: string[];
  rows: ReactNode[][];
}) {
  const [shown, setShown] = useState(PAGE);
  return (
    <Section title={`${title} (${rows.length})`} note={note}>
      <DataTable columns={columns} rows={rows.slice(0, shown)} />
      {shown < rows.length ? (
        <button type="button" className="more" onClick={() => setShown(shown + PAGE * 4)}>
          Show {Math.min(PAGE * 4, rows.length - shown)} more of {rows.length}
        </button>
      ) : rows.length > PAGE ? (
        <button type="button" className="more" onClick={() => setShown(PAGE)}>
          Collapse
        </button>
      ) : null}
    </Section>
  );
}

function boolChip(value: unknown, count: number | null) {
  if (value !== true) return <span className="chip chip--none">absent</span>;
  return (
    <span className="chip chip--pass" title={value === true ? "present" : undefined}>
      {count !== null ? formatCount(count) : "yes"}
    </span>
  );
}

function flatten(object: JsonObject | null, prefix = ""): Array<[string, JsonValue]> {
  if (object === null) return [];
  const out: Array<[string, JsonValue]> = [];
  for (const [key, value] of Object.entries(object)) {
    const child = asObject(value);
    if (child !== null) {
      out.push(...flatten(child, prefix === "" ? key : `${prefix}.${key}`));
    } else {
      out.push([prefix === "" ? key : `${prefix}.${key}`, value]);
    }
  }
  return out;
}

function numOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function abbrev(value: string | null): string {
  if (value === null) return "—";
  return value.length <= 20 ? value : `${value.slice(0, 12)}…`;
}
