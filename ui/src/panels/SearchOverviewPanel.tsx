/**
 * Search overview - the whole search on one page.
 *
 * The source is `/console/p2overview`, which the data layer computes from the P2 chain records
 * alone (PD61: no second registry derivation). This panel therefore renders the service's numbers
 * and derives no statistic of its own. It does three things:
 *
 *  - **states every aggregate with its provenance.** A metric's `value` may be null; the record
 *    names the `records_lacking` and gives a `reason`. Both are shown, and a null is never
 *    rendered as a zero.
 *  - **draws the funnel with the funnel's own counts.** The bar length is a presentation of the
 *    largest stated count; the number beside it is the service's.
 *  - **draws the two cumulative charts D180 asks for.** The service contract carries per-campaign
 *    values, not a cumulative series, so the line is the labelled running sum of those stated
 *    values in chain order. It stops at the first campaign whose value is not stated: continuing
 *    would silently treat a missing measurement as zero.
 *
 * The endpoint is being extended in parallel, so every top-level key is read defensively. A
 * missing section is an absent section, reported as such, while the rest of the page renders.
 */
import { useMemo, useState } from "react";
import { LineChart, type ChartPoint } from "../chart/LineChart";
import { AbsentBlock, ConsoleHead, NotStated } from "../components/ConsoleStates";
import { PanelShell, Section, StatTile } from "../components/Panel";
import { LIVE_POLL_MS } from "../console/config";
import type {
  OverviewCampaignRow,
  OverviewMetric,
  OverviewTotalName,
  OverviewTotals,
  P2OverviewPayload,
} from "../console/types";
import { useConsole } from "../console/useConsole";
import { formatInteger } from "../format/numbers";

/** Units are explicit in the label so no reader has to infer them. */
type Unit = "count" | "usd" | "seconds" | "rate";

/** The six totals that get a KPI tile. The rest are rendered in the table and the detail panels. */
const TOTAL_TILES: { name: OverviewTotalName; label: string; unit: Unit }[] = [
  { name: "unique_evaluations_used", label: "total unique evaluations", unit: "count" },
  { name: "admitted", label: "proposals admitted", unit: "count" },
  { name: "primary_arrivals", label: "primary-test arrivals", unit: "count" },
  { name: "promotions", label: "promotions", unit: "count" },
  { name: "model_cost", label: "model cost sum (USD)", unit: "usd" },
  { name: "usd_upper_bound", label: "priced upper bound sum (USD)", unit: "usd" },
];

export function SearchOverviewPanel() {
  const overview = useConsole<P2OverviewPayload>("/p2overview", { pollMs: LIVE_POLL_MS });
  const payload = overview.data;

  return (
    <PanelShell
      title="Search overview - the whole search at a glance"
      contract="Reads /console/p2overview, which the service computes from the P2 chain records alone. Every aggregate is the service's own, with the records that lack a value named beside it; a null is a missing measurement, never a zero. The funnel uses the funnel's own counts."
    >
      <ConsoleHead
        endpoint="/console/p2overview"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={overview.loading}
        error={overview.error}
        pollMs={LIVE_POLL_MS}
        onRefresh={overview.refresh}
      />

      {overview.endpointMissing ? (
        <p className="state state--error">
          <strong>The console service does not answer this endpoint.</strong> The service may predate this panel, or{" "}
          <code>VITE_CONSOLE_BASE</code> may point at something else.
        </p>
      ) : null}

      {overview.error !== null && !overview.endpointMissing ? (
        <p className="state state--error">
          <strong>The last read failed.</strong> {overview.error}
          {payload !== null ? " The last good document is still shown, with its own as-of time." : ""}
        </p>
      ) : null}

      {payload !== null ? (
        <>
          <Section title="Campaigns">
            <div className="tallies">
              {countTile("campaigns recorded", payload.campaigns?.recorded)}
              {countTile("campaigns in progress", payload.campaigns?.in_progress)}
              {countTile("campaigns total", payload.campaigns?.total)}
            </div>
            <p className="section__note">
              A campaign with a written record is recorded; a campaign directory with a world and no record yet is in
              progress. The counts are the service&rsquo;s.
            </p>
          </Section>

          <Section title="Totals and averages">
            <div className="tiles">
              {TOTAL_TILES.map((tile) => (
                <MetricTile
                  key={tile.name}
                  label={tile.label}
                  unit={tile.unit}
                  metric={payload.totals?.[tile.name]}
                />
              ))}
              <MetricTile
                label="avg cost per evaluation (USD)"
                unit="usd"
                metric={payload.averages?.per_evaluation?.cost}
              />
              <MetricTile
                label="avg evaluation seconds (s)"
                unit="seconds"
                metric={payload.averages?.per_evaluation?.seconds}
              />
              <MetricTile label="reuse rate" unit="rate" metric={payload.averages?.reuse_rate} />
            </div>
            <p className="section__note">
              These are the service&rsquo;s aggregates over the campaign records. A metric whose value is null names the
              records that lack it and the reason; a value with some records lacking is still shown, with those records
              named. No null is read as a zero.
            </p>
          </Section>

          <Section title="Funnel">
            <Funnel rows={payload.funnel ?? null} />
            <p className="section__note">
              Proposals, admitted proposals, evaluations, cost-screen survivors, primary-test arrivals and promotions,
              in the service&rsquo;s own order and with its own counts. The bars only compare these counts with one
              another; no rate or conversion figure is computed.
            </p>
          </Section>

          <Section title="Per campaign">
            <CampaignTable rows={payload.per_campaign ?? null} totals={payload.totals ?? null} />
          </Section>

          <Section title="Cumulative unique evaluations">
            <CumulativeChart
              title="Cumulative unique evaluations, by campaign"
              seriesLabel="unique evaluations"
              yCaption="cumulative unique evaluations"
              field="unique_evaluations_used"
              rows={payload.per_campaign ?? null}
              totals={payload.totals ?? null}
              format={(value) => `${formatInteger(value)}`}
            />
          </Section>

          <Section title="Cumulative model cost">
            <CumulativeChart
              title="Cumulative model cost, by campaign"
              seriesLabel="model cost (USD)"
              yCaption="cumulative model cost (USD)"
              field="model_cost"
              rows={payload.per_campaign ?? null}
              totals={payload.totals ?? null}
              format={(value) => `${formatCumulative(value)} USD`}
            />
          </Section>

          <Section title="Exits by stage">
            <ExitsByStage exits={payload.exits_by_stage ?? null} />
          </Section>
        </>
      ) : null}
    </PanelShell>
  );
}

function countTile(label: string, value: number | null | undefined) {
  return (
    <span className="tally" key={label}>
      <span className="tally__value">
        {typeof value === "number" && Number.isFinite(value) ? formatInteger(value) : <NotStated what={label} />}
      </span>
      <span className="tally__label">{label}</span>
    </span>
  );
}

/** One KPI. A null value shows the service's reason; the note names the records that lack it. */
function MetricTile({ label, metric, unit }: { label: string; metric: OverviewMetric | undefined; unit: Unit }) {
  const value =
    metric === undefined ? (
      <NotStated what={label} />
    ) : metric.value === null ? (
      <span className="not-stated">
        not stated
        {metric.reason !== null ? ` (${metric.reason})` : ""}
      </span>
    ) : (
      <StatedValue value={metric.value} unit={unit} />
    );
  return <StatTile label={label} value={value} note={metricNote(metric)} />;
}

function metricNote(metric: OverviewMetric | undefined): string | undefined {
  if (metric === undefined) return undefined;
  const parts: string[] = [];
  if (metric.records_lacking.length > 0) {
    parts.push(`records lacking this value: ${metric.records_lacking.join(", ")}`);
  }
  if (metric.value !== null && metric.reason !== null) {
    parts.push(metric.reason);
  }
  if (parts.length === 0 && metric.value !== null && metric.value !== undefined) {
    return undefined;
  }
  return parts.length > 0 ? parts.join(" - ") : undefined;
}

function StatedValue({ value, unit }: { value: number; unit: Unit }) {
  if (unit === "usd") {
    return (
      <>
        <code>{String(value)}</code> USD
      </>
    );
  }
  if (unit === "seconds") {
    return (
      <>
        <code>{String(value)}</code> s
      </>
    );
  }
  if (unit === "rate") {
    return <code>{String(value)}</code>;
  }
  return <>{formatInteger(value)}</>;
}

/** The funnel, with a labelled bar per stage and an honest null row. */
function Funnel({ rows }: { rows: P2OverviewPayload["funnel"] }) {
  if (rows === null || rows === undefined) {
    return <AbsentBlock headline="The service states no funnel" lines={["No stage is shown rather than a funnel of zeros."]} />;
  }
  if (rows.length === 0) {
    return <p className="state state--none">The service states an empty funnel: no proposal was counted at any stage.</p>;
  }
  const max = Math.max(0, ...rows.map((row) => (row.count === null ? 0 : row.count)));
  return (
    <>
      <div className="funnel" role="list">
        {rows.map((row) => {
          const width = row.count === null || max <= 0 ? 0 : Math.max(0, Math.min(100, (row.count / max) * 100));
          return (
            <div className="funnel__row" role="listitem" key={row.stage}>
              <span className="funnel__stage">{row.stage}</span>
              <span className="funnel__track" aria-hidden="true">
                {row.count === null ? null : <span className="funnel__fill" style={{ width: `${width}%` }} />}
              </span>
              <span className="funnel__count">
                {row.count === null ? (
                  <span className="not-stated">
                    not stated
                    {row.reason !== null ? ` (${row.reason})` : ""}
                  </span>
                ) : (
                  formatInteger(row.count)
                )}
              </span>
            </div>
          );
        })}
      </div>
    </>
  );
}

type SortKey =
  | "campaign_id"
  | "status"
  | "rounds_count"
  | "stop_reason"
  | "proposed"
  | "unique_evaluations_used"
  | "model_cost"
  | "campaign_seconds"
  | "promotions";

const TABLE_COLUMNS: { key: SortKey; label: string }[] = [
  { key: "campaign_id", label: "campaign" },
  { key: "status", label: "status" },
  { key: "rounds_count", label: "rounds" },
  { key: "stop_reason", label: "stop reason" },
  { key: "proposed", label: "proposals" },
  { key: "unique_evaluations_used", label: "unique evals" },
  { key: "model_cost", label: "cost (USD)" },
  { key: "campaign_seconds", label: "seconds (s)" },
  { key: "promotions", label: "promotions" },
];

/** The per-campaign table; a header click toggles the sort, with nulls last in both directions. */
function CampaignTable({
  rows,
  totals,
}: {
  rows: OverviewCampaignRow[] | null;
  totals: Partial<OverviewTotals> | null;
}) {
  const [sort, setSort] = useState<{ key: SortKey; direction: "asc" | "desc" }>({ key: "campaign_id", direction: "asc" });

  const sorted = useMemo(() => {
    if (rows === null) return [];
    return [...rows].sort((left, right) => {
      const leftValue = sortValue(left, sort.key);
      const rightValue = sortValue(right, sort.key);
      if (leftValue === null && rightValue === null) return 0;
      if (leftValue === null) return 1;
      if (rightValue === null) return -1;
      const compared =
        typeof leftValue === "number" && typeof rightValue === "number"
          ? leftValue - rightValue
          : String(leftValue).localeCompare(String(rightValue));
      return sort.direction === "asc" ? compared : -compared;
    });
  }, [rows, sort]);

  if (rows === null) {
    return (
      <AbsentBlock
        headline="The service states no per-campaign rows"
        lines={["No row is shown rather than a row of zeros."]}
      />
    );
  }
  if (rows.length === 0) {
    return <p className="state state--none">The service states an empty per-campaign list.</p>;
  }

  const toggle = (key: SortKey) =>
    setSort((current) =>
      current.key === key
        ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "asc" },
    );

  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            {TABLE_COLUMNS.map((column) => (
              <th
                key={column.key}
                scope="col"
                aria-sort={
                  sort.key === column.key ? (sort.direction === "asc" ? "ascending" : "descending") : "none"
                }
              >
                <button type="button" className="table__sort" onClick={() => toggle(column.key)}>
                  {column.label}
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => (
            <tr key={row.campaign_id}>
              {TABLE_COLUMNS.map((column) => (
                <td key={column.key}>{cell(row, column.key, totals)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function sortValue(row: OverviewCampaignRow, key: SortKey): string | number | null {
  if (key === "campaign_id") return row.campaign_id;
  if (key === "status") return row.status ?? null;
  if (key === "stop_reason") return row.stop_reason ?? null;
  if (key === "rounds_count") return row.rounds_count ?? null;
  if (key === "proposed") return row.proposed ?? null;
  if (key === "unique_evaluations_used") return row.unique_evaluations_used ?? null;
  if (key === "model_cost") return row.model_cost ?? null;
  if (key === "campaign_seconds") return row.campaign_seconds ?? null;
  return row.promotions ?? null;
}

function metricForSortKey(key: SortKey): OverviewTotalName | null {
  if (key === "rounds_count" || key === "stop_reason") return "rounds";
  if (key === "proposed") return "proposed";
  if (key === "unique_evaluations_used") return "unique_evaluations_used";
  if (key === "model_cost") return "model_cost";
  if (key === "campaign_seconds") return "campaign_seconds";
  if (key === "promotions") return "promotions";
  return null;
}

function cell(row: OverviewCampaignRow, key: SortKey, totals: Partial<OverviewTotals> | null) {
  if (key === "campaign_id") {
    return (
      <code title={row.record_sha256 === undefined || row.record_sha256 === null ? "the service states no record digest" : `record sha256 ${row.record_sha256}`}>
        {row.campaign_id}
      </code>
    );
  }
  if (key === "status") {
    return <CampaignStatus status={row.status} />;
  }
  if (key === "stop_reason") {
    if (row.stop_reason === undefined || row.stop_reason === null || row.stop_reason === "") {
      return <UnstatedCell row={row} metric="rounds" totals={totals} />;
    }
    return <code>{row.stop_reason}</code>;
  }
  const value = sortValue(row, key);
  if (value === null) {
    const metric = metricForSortKey(key);
    return metric === null ? <span className="not-stated">not stated</span> : <UnstatedCell row={row} metric={metric} totals={totals} />;
  }
  if (typeof value !== "number") return <span className="not-stated">not stated</span>;
  if (key === "model_cost") {
    return (
      <>
        <code>{String(value)}</code> USD
      </>
    );
  }
  if (key === "campaign_seconds") {
    return (
      <>
        <code>{String(value)}</code> s
      </>
    );
  }
  return <>{formatInteger(value)}</>;
}

function CampaignStatus({ status }: { status: OverviewCampaignRow["status"] }) {
  if (status === "recorded") return <span className="chip chip--pass">recorded</span>;
  if (status === "in_progress") return <span className="chip chip--warn">running</span>;
  return <NotStated what="a status" />;
}

/** A null table cell: never a zero, and the aggregate's own reason when it names this campaign. */
function UnstatedCell({
  row,
  metric,
  totals,
}: {
  row: OverviewCampaignRow;
  metric: OverviewTotalName;
  totals: Partial<OverviewTotals> | null;
}) {
  const aggregate = totals?.[metric];
  const reason =
    aggregate !== undefined && aggregate.records_lacking.includes(row.campaign_id) ? aggregate.reason : null;
  return (
    <span className="not-stated">
      not stated
      {reason !== null ? ` (${reason})` : ""}
    </span>
  );
}

type CumulativeField = "unique_evaluations_used" | "model_cost";

interface CumulativeResult {
  points: ChartPoint[];
  /** The campaign at which the line had to stop, or null when every row stated a value. */
  stoppedAt: { campaign_id: string; reason: string | null } | null;
}

/**
 * The labelled running sum of one per-campaign column, in chain order.
 *
 * A null stops the line. The alternative - skipping the campaign - would publish a cumulative
 * number that is larger than the records support; treating it as zero would be the exact lie this
 * console exists to prevent.
 */
function cumulativeSeries(
  rows: OverviewCampaignRow[] | null,
  field: CumulativeField,
  totals: Partial<OverviewTotals> | null,
  format: (value: number) => string,
): CumulativeResult {
  const points: ChartPoint[] = [];
  if (rows === null) return { points, stoppedAt: null };
  let running = 0;
  for (const row of rows) {
    const value = field === "unique_evaluations_used" ? (row.unique_evaluations_used ?? null) : (row.model_cost ?? null);
    if (value === null) {
      const aggregate = totals?.[field];
      return {
        points,
        stoppedAt: {
          campaign_id: row.campaign_id,
          reason:
            aggregate !== undefined && aggregate.records_lacking.includes(row.campaign_id)
              ? aggregate.reason
              : null,
        },
      };
    }
    running += value;
    points.push({ x: row.campaign_id, y: running, label: format(running), exact: true });
  }
  return { points, stoppedAt: null };
}

/** Model-cost sums are rounded to 6 dp for display, so binary-addition noise is not shown as data. */
function formatCumulative(value: number): string {
  return String(Number(value.toFixed(6)));
}

function CumulativeChart({
  title,
  seriesLabel,
  yCaption,
  field,
  rows,
  totals,
  format,
}: {
  title: string;
  seriesLabel: string;
  yCaption: string;
  field: CumulativeField;
  rows: OverviewCampaignRow[] | null;
  totals: Partial<OverviewTotals> | null;
  format: (value: number) => string;
}) {
  const result = cumulativeSeries(rows, field, totals, format);
  const fieldLabel = field === "model_cost" ? "model cost" : "unique evaluation count";

  if (result.points.length === 0) {
    return (
      <AbsentBlock
        headline="No cumulative series is drawn"
        lines={[
          rows === null
            ? "The service states no per-campaign rows."
            : rows.length === 0
              ? "The service states an empty per-campaign list, so there is nothing to accumulate."
              : "The first campaign states no value, so the running sum cannot start.",
          result.stoppedAt === null
            ? ""
            : `${result.stoppedAt.campaign_id} states no ${fieldLabel}${result.stoppedAt.reason === null ? "." : ` (${result.stoppedAt.reason}).`}`,
          "The line is not started from a zero: a missing measurement is not a measurement of zero.",
        ]}
      />
    );
  }

  return (
    <>
      <LineChart
        title={title}
        series={[{ id: field, label: seriesLabel, points: result.points }]}
        xCaption="campaign (chain order)"
        yCaption={yCaption}
        provenance="/console/p2overview per_campaign - each point is the running sum of the service's per-campaign values, in chain order"
      />
      {result.stoppedAt !== null ? (
        <p className="state state--none">
          The line stops at <code>{result.stoppedAt.campaign_id}</code>: it states no {fieldLabel}
          {result.stoppedAt.reason === null ? "." : ` (${result.stoppedAt.reason}).`} Later campaigns are not placed on
          the line, because continuing would treat the missing value as zero.
        </p>
      ) : null}
    </>
  );
}

function ExitsByStage({ exits }: { exits: Record<string, number> | null }) {
  if (exits === null) {
    return <p className="state state--none">The service states no exits-by-stage counts.</p>;
  }
  const entries = Object.entries(exits);
  if (entries.length === 0) {
    return <p className="state state--none">The service states an empty map: no proposal left the pipeline.</p>;
  }
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">stage</th>
            <th scope="col">exits</th>
          </tr>
        </thead>
        <tbody>
          {entries.map(([stage, count]) => (
            <tr key={stage}>
              <td>
                <code>{stage}</code>
              </td>
              <td>{formatInteger(count)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
