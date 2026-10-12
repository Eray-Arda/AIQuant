/**
 * Panel 6 — PB5 frozen crypto baselines.
 *
 * `reports/pb5/baselines.json` does not exist yet — the pair is still running — so this panel
 * is built against the WRITER's contract (`src/aiquant/crypto/baselines/report.py` +
 * `baselines_cli.py`), not against a sample. It lights up the moment the file appears, and
 * until then it says "not produced yet" without a placeholder anywhere.
 *
 * Shapes this panel relies on, all from the writer:
 *  - `baselines` and `packets` are NAME-KEYED MAPS (no `name` field inside), rendered in the
 *    writer's own `BASELINE_REPORT_ORDER`.
 *  - `header.funding_coverage` is present ONLY when the run had settlement holes; its absence
 *    is the ordinary case and is not an error.
 *  - The published daily series are the encoded form: plain string when the exact text fits
 *    under 200 characters, otherwise `{decimal, decimal_is_exact, fraction_chars,
 *    fraction_sha256}`. The chart plots the `decimal` field and the exactness flag is carried
 *    through to the tooltip.
 */
import { asArray, asObject, asString, entriesInOrder, type JsonObject } from "../artifacts/types";
import { ArtifactSection, DataTable, KeyValue, KeyValueList, PanelShell, Section, StatTile } from "../components/Panel";
import { EncodedValue } from "../components/EncodedValue";
import { Verdict } from "../components/Status";
import { LineChart, type ChartSeries } from "../chart/LineChart";
import { numericValueOf } from "../chart/values";
import { formatCount, formatTimestampUtc } from "../format/datetime";

/** The writer's own display order (`baselines_cli.BASELINE_REPORT_ORDER`). */
const BASELINE_ORDER = ["trend", "xsmom", "venue_benchmark", "carry"] as const;

export function Pb5Panel() {
  return (
    <PanelShell
      title="PB5 — frozen crypto baselines"
      contract="The Phase 0B baselines, frozen before any agent search: their identity, per-baseline summary, the daily series, the funding-coverage block when the run had holes, and the freeze manifest. Rendered from reports/pb5/baselines.json and reports/pb5/baseline_freeze.json."
    >
      <ArtifactSection
        id="pb5_baselines"
        hint="Produced by `make crypto-baselines` (run A with --freeze). The full-span run takes hours; until it lands the panel stays empty on purpose."
      >
        {(artifact) => {
          const report = asObject(artifact.body);
          if (report === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <BaselinesBody report={report} />;
        }}
      </ArtifactSection>

      <ArtifactSection
        id="pb5_baseline_freeze"
        hint="Written by the same run under `--freeze`. `frozen_before_search` is pinned true."
      >
        {(artifact) => {
          const freeze = asObject(artifact.body);
          if (freeze === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <FreezeBody freeze={freeze} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

function BaselinesBody({ report }: { report: JsonObject }) {
  const header = asObject(report.header);
  const baselines = asObject(report.baselines);
  const packets = asObject(report.packets);
  const fundingCoverage = asObject(header?.funding_coverage);
  const labels = asObject(report.labels);
  const exceptions = asArray(report.exceptions) ?? [];
  const comparators = asObject(report.comparators);
  const names = entriesInOrder(baselines, BASELINE_ORDER).map(([name]) => name);

  return (
    <>
      <Section title="Identity" note="header — the report's own account of what it is and what produced it.">
        {header === null ? (
          <p className="state state--none">The report states no <code>header</code>.</p>
        ) : (
          <>
            <div className="tiles">
              <StatTile label="Report" value={<code>{asString(header.report) ?? "—"}</code>} />
              <StatTile label="Decision days" value={formatCount(numOrNull(header.decision_days))} />
              <StatTile
                label="Sample"
                value={<code>{asString(header.sample_dates) ?? "—"}</code>}
              />
              <StatTile
                label="Starting equity (USD)"
                value={<code>{asString(header.starting_equity_usd) ?? "—"}</code>}
              />
            </div>
            <KeyValueList>
              <KeyValue label="Spec">
                <code>{asString(header.spec_status) ?? "—"}</code> <code>{asString(header.spec_path) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="Spec file SHA-256">
                <code title={asString(header.spec_file_sha256) ?? undefined}>{abbrev(asString(header.spec_file_sha256))}</code>
              </KeyValue>
              <KeyValue label="Spec canonical SHA-256">
                <code title={asString(header.spec_canonical_json_sha256) ?? undefined}>
                  {abbrev(asString(header.spec_canonical_json_sha256))}
                </code>
              </KeyValue>
              <KeyValue label="Code commit">
                <code>{asString(header.code_commit) ?? "—"}</code> <code>{asString(header.code_commit_short) ?? ""}</code>
              </KeyValue>
              <KeyValue label="Source digest">
                <code title={asString(header.source_digest) ?? undefined}>{abbrev(asString(header.source_digest))}</code>
              </KeyValue>
              <KeyValue label="Venue">{asString(header.venue)}</KeyValue>
              <KeyValue label="Verdict label">
                <span className="chip chip--neutral">{asString(header.verdict_label) ?? "—"}</span>
              </KeyValue>
              <KeyValue label="Fill convention">{asString(header.fill_convention)}</KeyValue>
              <KeyValue label="Cost scenario">{asString(header.cost_scenario)}</KeyValue>
              <KeyValue label="Annualization">{asString(header.annualization)}</KeyValue>
              <KeyValue label="Precision">{asString(header.precision)}</KeyValue>
              <KeyValue label="Eligible source">{asString(header.eligible_source)}</KeyValue>
              <KeyValue label="No flattering window">{asString(header.no_flattering_window)}</KeyValue>
              {asString(header.decision_span) !== null ? (
                <KeyValue label="Decision span">{asString(header.decision_span)}</KeyValue>
              ) : null}
            </KeyValueList>
          </>
        )}
      </Section>

      <Section title="Per-baseline summary" note="packets.<name> — cumulative return, drawdown and the worst day/week, exactly as published.">
        {packets === null ? (
          <p className="state state--none">The report states no <code>packets</code>.</p>
        ) : (
          <DataTable
            columns={[
              "Baseline",
              "Cumulative return",
              "Cumulative equity (USD)",
              "Max drawdown",
              "Drawdown window",
              "Worst day",
              "Worst week",
              "Sharpe (with stderr)",
              "Mean daily",
            ]}
            rows={entriesInOrder(packets, BASELINE_ORDER).map(([name, packet]) => {
              const object = asObject(packet) ?? {};
              const equity = asObject(object.cumulative_equity);
              const drawdown = asObject(object.maximum_drawdown_and_duration);
              const worst = asObject(object.worst_day_and_week);
              const sharpe = asObject(object.sharpe_with_uncertainty);
              const daily = asObject(object.daily_mean_and_standard_deviation);
              return [
                <code key="n">{name}</code>,
                <EncodedValue key="cr" value={equity?.return} percent />,
                <EncodedValue key="ce" value={equity?.usd} />,
                <EncodedValue key="md" value={drawdown?.max_drawdown} percent />,
                <span key="dw">
                  {drawdown?.start === null || drawdown?.start === undefined ? (
                    <span className="value--absent">—</span>
                  ) : (
                    <code>
                      {asString(drawdown.start)} → {asString(drawdown.end) ?? "—"}
                    </code>
                  )}
                  {typeof drawdown?.duration_days === "number" ? (
                    <span className="value__note"> {drawdown.duration_days} days</span>
                  ) : null}
                </span>,
                <span key="wd">
                  <EncodedValue value={worst?.worst_day} percent />
                  {asString(worst?.worst_day_date) !== null ? (
                    <span className="value__note"> {asString(worst?.worst_day_date)}</span>
                  ) : null}
                </span>,
                <span key="ww">
                  <EncodedValue value={worst?.worst_week} percent />
                  {asString(worst?.worst_week_start) !== null ? (
                    <span className="value__note"> wk of {asString(worst?.worst_week_start)}</span>
                  ) : null}
                </span>,
                <span key="sh">
                  <EncodedValue value={sharpe?.sharpe} />
                  <span className="value__note"> stderr {asString(sharpe?.stderr) ?? "—"}</span>
                </span>,
                <EncodedValue key="md2" value={daily?.mean} />,
              ];
            })}
          />
        )}
      </Section>

      <FundingCoverage block={fundingCoverage} />

      <Section title="Labels" note="The declared label vocabulary. `forbidden_label_absent` is the report's own check.">
        <div className="notice notice--ok">
          <span className="notice__flag">
            forbidden label absent: <strong>{String(report.forbidden_label_absent)}</strong>
          </span>
        </div>
        {labels !== null ? (
          <KeyValueList>
            {Object.entries(labels).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                <span className="prose">{asString(value) ?? ""}</span>
              </KeyValue>
            ))}
          </KeyValueList>
        ) : null}
      </Section>

      <DailySeriesChart baselines={baselines} names={names} />

      <Section title="Per-baseline detail" note="baselines.<name> — the published series and the drawdown block.">
        {baselines === null ? (
          <p className="state state--none">The report states no <code>baselines</code>.</p>
        ) : (
          names.map((name) => <BaselineDetail key={name} name={name} source={asObject(baselines[name])} />)
        )}
      </Section>

      {comparators !== null && Object.keys(comparators).length > 0 ? (
        <Section title="Comparators">
          <KeyValueList>
            {Object.entries(comparators).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                <code>{JSON.stringify(value)}</code>
              </KeyValue>
            ))}
          </KeyValueList>
        </Section>
      ) : null}

      {exceptions.length > 0 ? (
        <Section title="Exceptions stated by the report">
          {exceptions.map((item, index) => {
            const object = asObject(item);
            return (
              // eslint-disable-next-line react/no-array-index-key
              <details className="exception" key={index} open>
                <summary className="exception__summary">
                  <code className="exception__id">{asString(object?.id) ?? "?"}</code>
                  <span className="exception__missing">{asString(object?.missing_evidence)}</span>
                </summary>
                <KeyValueList>
                  <KeyValue label="Claim prevented">{asString(object?.claim_prevented)}</KeyValue>
                  <KeyValue label="Work still permitted">{asString(object?.work_still_permitted)}</KeyValue>
                  <KeyValue label="Fallback">{asString(object?.fallback)}</KeyValue>
                  <KeyValue label="Closure condition">{asString(object?.closure_condition)}</KeyValue>
                </KeyValueList>
              </details>
            );
          })}
        </Section>
      ) : null}

      {asString(report.enduring_rule) !== null ? (
        <Section title="Enduring rule">
          <p className="rule">
            <q>{asString(report.enduring_rule)}</q>
          </p>
        </Section>
      ) : null}
    </>
  );
}

/**
 * The funding-coverage block. Absent by design on a run with no settlement holes — the writer
 * only adds the key when a hole exists, so its absence is the ordinary, healthy case and is
 * reported as such rather than as missing data.
 */
function FundingCoverage({ block }: { block: JsonObject | null }) {
  if (block === null) {
    return (
      <Section title="Funding coverage">
        <p className="state state--none">
          The report states no <code>header.funding_coverage</code>. The writer adds that block only when the run records
          settlement holes, so its absence means no hole was recorded — not that coverage is unknown.
        </p>
      </Section>
    );
  }
  return (
    <Section title="Funding coverage" note={asString(block.definition)}>
      <DataTable
        columns={["Baseline", "Settlements found", "Settlements missing", "Settlements expected", "Coverage", "Holes listed in"]}
        rows={entriesInOrder(block.baselines, BASELINE_ORDER).map(([name, value]) => {
          const object = asObject(value) ?? {};
          return [
            <code key="n">{name}</code>,
            formatCount(numOrNull(object.settlements_found)),
            formatCount(numOrNull(object.settlements_missing)),
            formatCount(numOrNull(object.settlements_expected)),
            <code key="c">{asString(object.coverage) ?? "—"}</code>,
            asString(object.holes_listed_in) ?? "—",
          ];
        })}
      />
    </Section>
  );
}

/**
 * The per-day chart of the published series.
 *
 * The x labels come from the baseline's own `eligible_count` day→count map when its length
 * matches the series (which is the calendar route the C0b reader uses); otherwise the points
 * are labelled by position. Nothing is interpolated: a value the writer did not publish is
 * not plotted.
 */
function DailySeriesChart({ baselines, names }: { baselines: JsonObject | null; names: string[] }) {
  if (baselines === null || names.length === 0) return null;

  const series: ChartSeries[] = [];
  for (const name of names) {
    const source = asObject(baselines[name]);
    if (source === null) continue;
    const values = asArray(source.daily_net_account_returns);
    if (values === null || values.length === 0) continue;

    const dayKeys = Object.keys(asObject(source.eligible_count) ?? {}).sort();
    const useDays = dayKeys.length === values.length;

    const points = values
      .map((value, index) => {
        const y = numericValueOf(value);
        if (y === null) return null;
        const object = asObject(value);
        return {
          x: useDays ? (dayKeys[index] ?? "") : `#${index + 1}`,
          y,
          label: object === null ? String(value) : (asString(object.decimal) ?? String(value)),
          exact: object === null ? undefined : object.decimal_is_exact === true,
        };
      })
      .filter((point): point is NonNullable<typeof point> => point !== null);

    if (points.length > 0) series.push({ id: name, label: name, points });
  }

  if (series.length === 0) {
    return (
      <Section title="Per-day series">
        <p className="state state--none">
          The report publishes no plottable <code>daily_net_account_returns</code>.
        </p>
      </Section>
    );
  }

  return (
    <Section
      title="Per-day series"
      note={
        <>
          <code>baselines.&lt;name&gt;.daily_net_account_returns</code>, one point per decision day. These are daily NET
          ACCOUNT RETURNS, not an equity level. A point is plotted only where the writer published a value; a value above
          the 200-character threshold is published as its digest and carries a rounded decimal, which the tooltip flags.
        </>
      }
    >
      <LineChart
        title="Daily net account returns"
        series={series}
        xCaption={series[0]?.points[0]?.x?.startsWith("#") === true ? "decision index" : "decision day"}
        yCaption="daily net account return"
        provenance="reports/pb5/baselines.json → baselines.<name>.daily_net_account_returns"
      />
    </Section>
  );
}

function BaselineDetail({ name, source }: { name: string; source: JsonObject | null }) {
  if (source === null) return null;
  const drawdown = asObject(source.drawdown);
  const costs = asObject(source.costs_by_component);
  const scenarios = asObject(source.cost_scenarios);
  const missing = asArray(source.missing_data_decisions) ?? [];

  return (
    <details className="account">
      <summary className="account__summary">
        <span className="account__factor">{name}</span>
        <span className="account__equity">{asString(source.label) ?? ""}</span>
        <span className="value__note">{asString(source.precision) ?? ""}</span>
        <span className="value__note">missing-data decisions: {missing.length}</span>
      </summary>
      <KeyValueList>
        <KeyValue label="Starting equity (USD)">
          <EncodedValue value={source.starting_equity_usd} />
        </KeyValue>
        <KeyValue label="Denominator">
          <EncodedValue value={source.denominator_usd} />
          <span className="value__note"> {asString(source.denominator_label) ?? ""}</span>
        </KeyValue>
        <KeyValue label="Drawdown">
          <EncodedValue value={drawdown?.max_drawdown} />
          <span className="value__note">
            {" "}
            duration {asString(drawdown?.max_drawdown_duration_days) ?? "—"} days ·{" "}
            {asString(drawdown?.start) === "" || asString(drawdown?.start) === null ? "—" : asString(drawdown?.start)} →{" "}
            {asString(drawdown?.end) === "" || asString(drawdown?.end) === null ? "—" : asString(drawdown?.end)}
          </span>
        </KeyValue>
        <KeyValue label="Costs by component">
          <code>{JSON.stringify(costs)}</code>
        </KeyValue>
        <KeyValue label="Cost scenarios">
          {scenarios === null ? (
            <span className="value--absent">—</span>
          ) : (
            <span className="inline-tags">
              {Object.keys(scenarios).map((key) => (
                <code className="tag" key={key}>
                  {key}
                </code>
              ))}
            </span>
          )}
        </KeyValue>
      </KeyValueList>

      <h5 className="account__segment-heading">Published series</h5>
      <p className="section__note">
        The first and last three published points of each series. Values above the writer's 200-character threshold appear
        as their digest with a rounded decimal, and are labelled as such.
      </p>
      <DataTable
        columns={["Series", "Length", "First three published values", "Last three published values"]}
        rows={(
          [
            ["net returns", source.daily_net_account_returns],
            ["no-cost returns", source.no_cost_daily_net_returns],
            ["funding", source.funding],
            ["trading costs", source.trading_costs],
            ["equity (USD)", source.equity_usd],
          ] as const
        ).map(([label, value]) => {
          const list = asArray(value) ?? [];
          return [
            <code key="s">{label}</code>,
            formatCount(list.length),
            <SeriesHead key="first" values={list.slice(0, 3)} />,
            <SeriesHead key="last" values={list.slice(-3)} />,
          ];
        })}
      />

      {missing.length > 0 ? (
        <>
          <h5 className="account__segment-heading">Missing-data decisions ({missing.length})</h5>
          <DataTable
            columns={["Day", "Instrument", "Reason code"]}
            rows={missing.slice(0, 25).map((item) => {
              const object = asObject(item) ?? {};
              return [asString(object.day) ?? "—", asString(object.instrument_id) ?? "—", asString(object.reason_code) ?? "—"];
            })}
          />
          {missing.length > 25 ? (
            <p className="state state--none">Showing the first 25 of {missing.length}; the artifact carries the rest.</p>
          ) : null}
        </>
      ) : null}
    </details>
  );
}

function FreezeBody({ freeze }: { freeze: JsonObject }) {
  const baselines = asObject(freeze.baselines);
  const denominators = asObject(freeze.denominators);

  return (
    <>
      <div className="tiles">
        <StatTile
          label="Frozen before search"
          value={<Verdict value={freeze.frozen_before_search === true ? "pass" : "fail"} />}
          note="frozen_before_search"
        />
        <StatTile label="Frozen at (UTC)" value={<code>{formatTimestampUtc(asString(freeze.frozen_at_utc)) ?? "—"}</code>} />
        <StatTile label="Code commit" value={<code>{asString(freeze.code_commit_short) ?? "—"}</code>} />
      </div>

      <KeyValueList>
        <KeyValue label="Spec">
          <code>{asString(freeze.spec_status) ?? "—"}</code> <code>{asString(freeze.spec_path) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Spec file SHA-256">
          <code title={asString(freeze.spec_file_sha256) ?? undefined}>{abbrev(asString(freeze.spec_file_sha256))}</code>
        </KeyValue>
        <KeyValue label="Spec canonical SHA-256">
          <code title={asString(freeze.spec_canonical_json_sha256) ?? undefined}>
            {abbrev(asString(freeze.spec_canonical_json_sha256))}
          </code>
        </KeyValue>
        <KeyValue label="Cost scenario">{asString(freeze.cost_scenario_label)}</KeyValue>
        <KeyValue label="Annualization">{asString(freeze.annualization_convention)}</KeyValue>
      </KeyValueList>

      {baselines !== null ? (
        <DataTable
          columns={["Baseline", "Canonical hash", "Module", "Module expected"]}
          rows={entriesInOrder(baselines, BASELINE_ORDER).map(([name, value]) => {
            const object = asObject(value) ?? {};
            return [
              <code key="n">{name}</code>,
              <code key="h" title={asString(object.canonical_hash) ?? undefined}>
                {abbrev(asString(object.canonical_hash))}
              </code>,
              <code key="m">{asString(object.module) ?? "—"}</code>,
              <code key="e">{asString(object.module_expected) ?? "—"}</code>,
            ];
          })}
        />
      ) : null}

      {denominators !== null ? (
        <KeyValueList>
          {Object.entries(denominators).map(([name, value]) => (
            <KeyValue label={`Denominator — ${name}`} key={name}>
              {asString(value)}
            </KeyValue>
          ))}
        </KeyValueList>
      ) : null}
    </>
  );
}

/** Three published values, each rendered through the encoded-number renderer. */
function SeriesHead({ values }: { values: unknown[] }) {
  if (values.length === 0) return <span className="value--absent">—</span>;
  return (
    <span className="inline-list-values">
      {values.map((value, index) => (
        // eslint-disable-next-line react/no-array-index-key
        <EncodedValue value={value} key={index} />
      ))}
    </span>
  );
}

function numOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function abbrev(value: string | null): string {
  if (value === null) return "—";
  return value.length <= 20 ? value : `${value.slice(0, 12)}…`;
}
