/**
 * Panel 4 — Equity reports.
 *
 * Three runner artifacts: the 36-account panel, the phase-2a performance packet, and the
 * phase-1 counts and signal distributions.
 *
 * **There is no equity series to chart, and this panel does not invent one.** Each account
 * publishes its daily series only as `account.daily_series_sha256` plus an observation count;
 * the curve itself is not committed. So the equity side of this panel is tables, and the
 * absence is stated on the page rather than papered over with a derived curve.
 *
 * Two of the artifacts are chained: `account_performance` and `performance` came from
 * different code commits and are NOT a single run, so each section prints its own provenance
 * instead of one shared footer.
 */
import type { ReactNode } from "react";
import { asArray, asObject, asString, get, type JsonObject } from "../artifacts/types";
import { ArtifactSection, DataTable, KeyValue, KeyValueList, PanelShell, Section, StatTile } from "../components/Panel";
import { EncodedValue } from "../components/EncodedValue";
import { Verdict } from "../components/Status";
import { LineChart, type ChartSeries } from "../chart/LineChart";
import { numericValueOf } from "../chart/values";
import { formatCount } from "../format/datetime";

const FACTORS = ["momentum", "lowvol"] as const;

export function EquityPanel() {
  return (
    <PanelShell
      title="Equity reports"
      contract="The equity engine's committed aggregates: the 36-account panel, the performance packet and the phase-1 counts. Rendered from reports/runner/*.json."
    >
      <Section title="Why there is no equity curve on this page">
        <div className="notice notice--withheld">
          <p className="notice__reason">
            No equity series is committed. Each account publishes its daily series only as{" "}
            <code>account.daily_series_sha256</code> and <code>account.daily_observations</code> — a digest and a count.
          </p>
          <p className="notice__consequence">
            PD61 forbids this UI from inventing a number or recalculating a statistic, so no curve is drawn here. The values
            committed are the scalar equity levels, which the tables below show as the artifacts state them.
          </p>
        </div>
      </Section>

      <ArtifactSection id="runner_account_performance" hint="Produced by `make runner-account`.">
        {(artifact) => {
          const report = asObject(artifact.body);
          if (report === null) return <NotAnObject />;
          return <AccountPerformance report={report} />;
        }}
      </ArtifactSection>

      <ArtifactSection id="runner_performance" hint="Produced by `make runner-performance`.">
        {(artifact) => {
          const report = asObject(artifact.body);
          if (report === null) return <NotAnObject />;
          return <Performance report={report} />;
        }}
      </ArtifactSection>

      <ArtifactSection id="runner_counts_and_distributions" hint="Produced by `make runner-counts`.">
        {(artifact) => {
          const report = asObject(artifact.body);
          if (report === null) return <NotAnObject />;
          return <Counts report={report} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

function NotAnObject() {
  return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
}

/* ------------------------------------------------------------------ account performance */

function AccountPerformance({ report }: { report: JsonObject }) {
  const summary = asObject(report.summary);
  const accounts = asArray(report.accounts) ?? [];
  const combination = asObject(report.segment_combination);

  return (
    <>
      <div className="tiles">
        <StatTile label="Runs" value={formatCount(numOrNull(summary?.runs))} />
        <StatTile label="Complete runs" value={formatCount(numOrNull(summary?.complete_runs))} />
        <StatTile label="Segments" value={formatCount(numOrNull(summary?.segments))} />
        <StatTile label="Flat segments" value={formatCount(numOrNull(summary?.flat_segments))} />
        <StatTile label="Unavailable months" value={formatCount(numOrNull(summary?.unavailable_months))} />
        <StatTile
          label="Engine raises"
          value={formatCount(numOrNull(get(summary, "engine_raises.total")))}
          note={String(get(summary, "engine_raises.recorded_not_swallowed") ?? "")}
        />
      </div>

      {combination !== null ? (
        <div className="notice notice--withheld">
          <div className="notice__row">
            <Verdict value={combination.status} />
            <code className="notice__code">{asString(combination.unresolved) ?? "U21"}</code>
          </div>
          <p className="notice__reason">{asString(combination.reason)}</p>
        </div>
      ) : null}

      <KeyValueList>
        <KeyValue label="Schema">
          <code>{asString(report.schema) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Spec">
          <code>{asString(report.spec_status) ?? "—"}</code> <code>{asString(report.spec_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Code commit">
          <code>{asString(get(report.header, "code_commit")) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Headline available">
          <Verdict value={summary?.headline_available === true ? "available" : "withheld_by_design"} />
        </KeyValue>
        <KeyValue label="Headline note">{asString(summary?.headline_note)}</KeyValue>
      </KeyValueList>

      <Section title={`Accounts (${accounts.length})`} note="One row per factor × portfolio × cost scenario × recovery variant.">
        <DataTable
          columns={[
            "Factor",
            "Portfolio",
            "Cost",
            "Recovery",
            "Status",
            "Final equity",
            "Sessions",
            "Obs.",
            "Daily series digest",
          ]}
          rows={accounts.map((item) => {
            const account = asObject(item) ?? {};
            const facts = asObject(account.account) ?? {};
            const cost = asObject(account.cost_scenario);
            const variant = asObject(account.recovery_variant);
            return [
              asString(account.factor) ?? "—",
              asString(account.portfolio_label) ?? "—",
              <code key="c">{asString(cost?.key) ?? "—"}</code>,
              <code key="v">{asString(variant?.fraction) ?? "—"}</code>,
              <Verdict key="s" value={account.status} />,
              <EncodedValue value={facts.final_equity} key="fe" />,
              formatCount(numOrNull(facts.sessions)),
              formatCount(numOrNull(facts.daily_observations)),
              <code key="d" title={asString(facts.daily_series_sha256) ?? undefined}>
                {(asString(facts.daily_series_sha256) ?? "—").replace(/^sha256:/, "").slice(0, 16)}…
              </code>,
            ];
          })}
        />
      </Section>

      {asString(report.limitations) !== null ? (
        <Section title="Limitations stated by the artifact">
          <p className="prose">{asString(report.limitations)}</p>
        </Section>
      ) : null}
    </>
  );
}

/* ---------------------------------------------------------------------- performance */

function Performance({ report }: { report: JsonObject }) {
  const cumulative = asObject(report.cumulative);
  const limitations = asArray(report.limitations) ?? [];

  return (
    <>
      <KeyValueList>
        <KeyValue label="Schema">
          <code>{asString(report.schema) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Path label">{asString(get(report.header, "path_label"))}</KeyValue>
        <KeyValue label="Code commit">
          <code>{asString(get(report.header, "code_commit")) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Detail rows">{formatCount(numOrNull(get(report.header, "detail.rows")))}</KeyValue>
        <KeyValue label="Detail digest">
          <code>{asString(get(report.header, "detail.sha256")) ?? "—"}</code>
          <span className="value__note"> at {asString(get(report.header, "detail.path")) ?? "—"}</span>
        </KeyValue>
      </KeyValueList>

      {cumulative === null ? (
        <p className="state state--none">The artifact states no <code>cumulative</code> block.</p>
      ) : (
        <>
          {FACTORS.map((factor) => (
            <CumulativeChart cumulative={cumulative} factor={factor} key={factor} />
          ))}
          <Section title="Cumulative points" note="cumulative.<factor>[].points — every published point, as text.">
            <CumulativeTable cumulative={cumulative} factor="momentum" />
          </Section>
        </>
      )}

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

/**
 * One chart per factor, three lines per chart (a line per recovery track). One axis, three
 * validated slots. The series is a RETURN, not an equity level, and the title says so.
 */
function CumulativeChart({ cumulative, factor }: { cumulative: JsonObject; factor: string }) {
  const tracks = asArray(cumulative[factor]);
  if (tracks === null || tracks.length === 0) return null;

  const series: ChartSeries[] = [];
  for (const track of tracks) {
    const object = asObject(track);
    if (object === null) continue;
    const fraction = asString(object.recovery_fraction) ?? "?";
    const points = asArray(object.points) ?? [];
    const chartPoints = points
      .map((point) => {
        const value = get(point, "cumulative_spread");
        const y = numericValueOf(value);
        if (y === null) return null;
        return {
          x: asString(get(point, "decision_date")) ?? "",
          y,
          label: displayOf(value),
          exact: asBooleanOf(value),
        };
      })
      .filter((point): point is NonNullable<typeof point> => point !== null);
    if (chartPoints.length === 0) continue;
    series.push({ id: `${factor}-${fraction}`, label: `${factor} · recovery ${fraction}`, points: chartPoints });
  }

  if (series.length === 0) {
    return (
      <p className="state state--none">
        The <code>{factor}</code> cumulative spread has no plottable points.
      </p>
    );
  }

  return (
    <LineChart
      title={`Cumulative economic-factor spread — ${factor}`}
      series={series}
      xCaption="decision date"
      yCaption="cumulative spread (a RETURN, not an equity level)"
      provenance="reports/runner/performance.json → cumulative.<factor>[].points[].cumulative_spread"
    />
  );
}

function CumulativeTable({ cumulative, factor }: { cumulative: JsonObject; factor: string }) {
  const tracks = asArray(cumulative[factor]) ?? [];
  const rows: ReactNode[][] = [];
  const pointsByTrack = tracks.map((track) => asArray(asObject(track)?.points) ?? []);
  const length = Math.max(0, ...pointsByTrack.map((points) => points.length));
  for (let index = 0; index < length; index += 1) {
    const cells: ReactNode[] = [];
    const first = pointsByTrack[0]?.[index];
    cells.push(<code key="d">{asString(get(first, "decision_date")) ?? "—"}</code>);
    for (const points of pointsByTrack) {
      const point = points[index];
      cells.push(<EncodedValue value={get(point, "cumulative_spread")} key={`c${cells.length}`} />);
    }
    rows.push(cells);
  }
  const headers = ["decision date", ...tracks.map((track) => `recovery ${asString(asObject(track)?.recovery_fraction) ?? "?"}`)];
  return <DataTable columns={headers} rows={rows} />;
}

/* --------------------------------------------------------------------------- counts */

function Counts({ report }: { report: JsonObject }) {
  const months = asArray(report.months) ?? [];
  const summary = asObject(report.summary);
  const first = asObject(summary?.first_month);
  const last = asObject(summary?.last_month);

  return (
    <>
      <div className="tiles">
        <StatTile label="Months" value={formatCount(numOrNull(summary?.n_months))} />
        <StatTile label="First month" value={<code>{asString(first?.decision_date) ?? "—"}</code>} note={`U = ${formatCount(numOrNull(first?.U))}`} />
        <StatTile label="Last month" value={<code>{asString(last?.decision_date) ?? "—"}</code>} note={`U = ${formatCount(numOrNull(last?.U))}`} />
        <StatTile label="Post-screen N" value={`${formatCount(numOrNull(summary?.post_screen_N_min))} – ${formatCount(numOrNull(summary?.post_screen_N_max))}`} />
      </div>

      <KeyValueList>
        <KeyValue label="Schema">
          <code>{asString(report.schema) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Scope">{asString(report.scope)}</KeyValue>
        <KeyValue label="Code commit">
          <code>{asString(get(report.header, "code_commit")) ?? "—"}</code>
        </KeyValue>
      </KeyValueList>

      <Section title="Monthly counts and signal distributions" note="months[] — U, the post-screen count, and each factor's signal distribution.">
        <DataTable
          columns={["Decision date", "U", "Post-screen N", "Factor", "Signal n", "Min", "Median", "Max", "Eligible"]}
          rows={months.flatMap((month) => {
            const object = asObject(month) ?? {};
            const date = asString(object.decision_date) ?? "—";
            const u = formatCount(numOrNull(object.U));
            const postScreen = formatCount(numOrNull(get(object, "gate.universe_count")));
            return FACTORS.map((factor) => {
              const block = asObject(object[factor]);
              const distribution = asObject(block?.signal_distribution);
              return [
                <code key="d">{date}</code>,
                u,
                postScreen,
                factor,
                formatCount(numOrNull(distribution?.count)),
                <EncodedValue value={distribution?.min} key="min" />,
                <EncodedValue value={distribution?.median} key="med" />,
                <EncodedValue value={distribution?.max} key="max" />,
                formatCount(numOrNull(block?.eligible_count)),
              ];
            });
          })}
        />
      </Section>
    </>
  );
}

/* -------------------------------------------------------------------------- helpers */

function numOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function displayOf(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  const object = asObject(value);
  return asString(object?.decimal) ?? "—";
}

function asBooleanOf(value: unknown): boolean | undefined {
  const object = asObject(value);
  const flag = object?.decimal_is_exact;
  return typeof flag === "boolean" ? flag : undefined;
}
