/**
 * Panel 7 — Gate B and Gate C.
 *
 * Neither record exists yet: `reports/gate_b/gate_b.json` is built by `make gate-b` (which
 * refuses until `reports/pb5/baselines.json` exists), and `reports/gate_c/gate_c.json` needs
 * the certification runs. Gate C's own README states the rule this panel follows: "a failed or
 * missing gate is reported, never faked". So each panel renders the record's rows and verdicts
 * when present, and a clean empty state when not.
 *
 * Both records use the same sign-off convention as Gate A: a row is never presented as signed
 * unless its `signature_status` says `SIGNED`.
 */
import { asArray, asObject, asString, get, scalarText, type JsonObject, type JsonValue } from "../artifacts/types";
import { ArtifactSection, DataTable, KeyValue, KeyValueList, PanelShell, Section, StatTile } from "../components/Panel";
import { SignOffStatus, Verdict } from "../components/Status";
import { formatCount } from "../format/datetime";

export function GateBPanel() {
  return (
    <PanelShell
      title="Gate B — crypto mechanics"
      contract="The Phase 0B gate: the B1/B2 ledger rows, the engine-agreement decomposition, the baseline verdicts and the decision. Rendered from reports/gate_b/gate_b.json."
    >
      <ArtifactSection
        id="gate_b_record"
        hint="Produced by `make gate-b`. The builder refuses (exit 2, naming reports/pb5/baselines.json) until the PB5 pair has been frozen, so nothing is faked in the meantime."
      >
        {(artifact) => {
          const record = asObject(artifact.body);
          if (record === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <GateBBody record={record} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

export function GateCPanel() {
  return (
    <PanelShell
      title="Gate C — reject noise"
      contract="The Phase 0C gate: the C1/C2 rows, the certification bounds, the power cells, the certified budget, and the C0b partition lock and MERNE measurement. Rendered from reports/gate_c/gate_c.json and reports/gate_c/c0b/*.json."
    >
      <ArtifactSection
        id="gate_c_record"
        hint="Produced by `make gate-c` once the certification runs exist. C0a fixed the schema and deliberately wrote no number and no placeholder that could be mistaken for one."
      >
        {(artifact) => {
          const record = asObject(artifact.body);
          if (record === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <GateCBody record={record} />;
        }}
      </ArtifactSection>

      <ArtifactSection id="c0b_partition_lock" hint="Written by `make c0b` at the write stage, which requires the PB5 freeze.">
        {(artifact) => {
          const lock = asObject(artifact.body);
          if (lock === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <PartitionLockBody lock={lock} />;
        }}
      </ArtifactSection>

      <ArtifactSection id="c0b_merne" hint="The measured discovery-region drag and MERNE, from the frozen PB5 report.">
        {(artifact) => {
          const merne = asObject(artifact.body);
          if (merne === null) return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
          return <MerneBody merne={merne} />;
        }}
      </ArtifactSection>
    </PanelShell>
  );
}

/* ------------------------------------------------------------------------------- Gate B */

function GateBBody({ record }: { record: JsonObject }) {
  const ledger = asObject(record.gate_ledger);
  const decision = asObject(record.decision);
  const signOffs = asArray(record.sign_offs) ?? [];

  return (
    <>
      <Section title="Record status">
        <div className="tiles">
          <StatTile label="Record status" value={<code>{scalarText(record.record_status) ?? "—"}</code>} />
          <StatTile label="Phase" value={<code>{scalarText(record.phase) ?? "—"}</code>} />
          <StatTile
            label="Signed by controller"
            value={<Verdict value={decision?.signed_by_controller === true ? "SIGNED" : "CONTROLLER-SIGNOFF-REQUIRED"} />}
          />
        </div>
      </Section>

      <Section title="Gate ledger — B1 / B2">
        <DataTable
          columns={["Row", "Gate", "Verdict", "Required evidence", "Decision if missing", "Triggered", "Narrow exceptions"]}
          rows={(["b1", "b2"] as const).map((key) => {
            const row = asObject(ledger?.[key]) ?? {};
            const narrow = asArray(row.narrow_exceptions) ?? [];
            return [
              <code key="id">{key.toUpperCase()}</code>,
              asString(row.gate) ?? "—",
              <Verdict key="v" value={row.verdict} />,
              asString(row.required_evidence) ?? "—",
              asString(row.decision_if_missing) ?? "—",
              row.decision_if_missing_triggered === true ? (
                <span className="chip chip--fail" key="t">
                  TRIGGERED
                </span>
              ) : (
                <span className="chip chip--neutral" key="t">
                  no
                </span>
              ),
              narrow.length === 0 ? <span key="n">none</span> : <span key="n">{narrow.map(String).join(", ")}</span>,
            ];
          })}
        />
      </Section>

      <Section title="Decision">
        {decision === null ? (
          <p className="state state--none">The record states no <code>decision</code>.</p>
        ) : (
          <KeyValueList>
            <KeyValue label="Outcome">
              <code className="value__text">{asString(decision.outcome) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="B rows with an open exception">{renderList(decision.b_rows_with_an_open_exception)}</KeyValue>
            <KeyValue label="Phase question">{asString(decision.phase_question)}</KeyValue>
            <KeyValue label="Phase product">{asString(decision.phase_product)}</KeyValue>
            <KeyValue label="Insufficient-evidence rule">{asString(decision.insufficient_evidence_rule)}</KeyValue>
            <KeyValue label="Reproducibility rule">{asString(decision.reproducibility_rule)}</KeyValue>
          </KeyValueList>
        )}
      </Section>

      <Section title="Engine agreement" note="source_manifest — the decomposition the record publishes.">
        <GenericBlock value={record.engine_agreement} />
      </Section>

      <Section title="Baseline verdicts">
        <GenericBlock value={record.baseline_verdicts} />
      </Section>

      <Section title="Exceptions">
        <GenericBlock value={record.exceptions} />
      </Section>

      <SignOffs rows={signOffs} />

      <Section title="Determinism">
        <GenericBlock value={record.determinism} />
      </Section>

      {asString(record.enduring_rule) !== null ? (
        <Section title="Enduring rule">
          <p className="rule">
            <q>{asString(record.enduring_rule)}</q>
          </p>
        </Section>
      ) : null}
    </>
  );
}

/* ------------------------------------------------------------------------------- Gate C */

function GateCBody({ record }: { record: JsonObject }) {
  const gates = asObject(record.gates);
  const certification = asObject(record.certification);
  const power = asObject(record.power);
  const budget = asObject(record.certified_budget);
  const partition = asObject(record.partition_lock);
  const limitations = asObject(record.limitations);
  const signOffs = asArray(record.sign_offs) ?? [];
  const sItems = asObject(record.s_item_evidence);

  return (
    <>
      <Section title="Record status">
        <div className="tiles">
          <StatTile label="Status" value={<Verdict value={record.status} />} />
          <StatTile label="Accounting fixtures" value={<Verdict value={record.accounting_fixtures_verdict} />} />
          <StatTile label="Structural traps" value={<Verdict value={record.structural_traps_verdict} />} />
          <StatTile
            label="Campaigns reaching the primary test"
            value={formatCount(numOrNull(record.campaigns_reaching_primary_test))}
          />
        </div>
        <KeyValueList>
          <KeyValue label="Spec">
            <code>{asString(get(record, "spec.status")) ?? "—"}</code> <code>{asString(get(record, "spec.path")) ?? "—"}</code>{" "}
            <code title={asString(get(record, "spec.sha256")) ?? undefined}>{asString(get(record, "spec.sha256")) ?? "—"}</code>
          </KeyValue>
          <KeyValue label="Code commit">
            <code>{asString(record.code_commit) ?? "—"}</code>
          </KeyValue>
          <KeyValue label="Seed manifest SHA-256">
            <code>{asString(record.seed_manifest_sha256) ?? "—"}</code>
          </KeyValue>
          <KeyValue label="Runtime and cost">
            <code>{JSON.stringify(asObject(record.runtime_and_cost))}</code>
          </KeyValue>
        </KeyValueList>
      </Section>

      <Section title="Gate ledger — C1 / C2">
        <DataTable
          columns={["Row", "Verdict", "Required evidence", "Decision if missing", "Evidence"]}
          rows={(["c1", "c2"] as const).map((key) => {
            const row = asObject(gates?.[key]) ?? {};
            return [
              <code key="id">{key.toUpperCase()}</code>,
              <Verdict key="v" value={row.verdict} />,
              asString(row.required_evidence) ?? "—",
              asString(row.decision_if_missing) ?? "—",
              asString(row.evidence) ?? "—",
            ];
          })}
        />
      </Section>

      <Section title="Partition lock" note="partition_lock — the locked regions the search may see.">
        {partition === null ? (
          <p className="state state--none">The record states no <code>partition_lock</code>.</p>
        ) : (
          <KeyValueList>
            {Object.entries(partition).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                {key.endsWith("digest") || key.endsWith("sha256") ? (
                  <code title={asString(value) ?? undefined}>{asString(value) ?? ""}</code>
                ) : (
                  <code>{asString(value) ?? JSON.stringify(value)}</code>
                )}
              </KeyValue>
            ))}
          </KeyValueList>
        )}
      </Section>

      <Section title="Certification" note="Decided per principal null design; pooling is reported for information only.">
        {certification === null ? (
          <p className="state state--none">The record states no <code>certification</code>.</p>
        ) : (
          <>
            <KeyValueList>
              <KeyValue label="Decided per design">
                <Verdict value={certification.decided_per_design === true ? "pass" : "fail"} />
              </KeyValue>
              <KeyValue label="Pooled reported for information only">
                <Verdict value={certification.pooled_reported_for_information_only === true ? "pass" : "fail"} />
              </KeyValue>
            </KeyValueList>
            <DataTable
              columns={["Design", "Campaigns", "Failures", "Upper 95% bound", "Method", "Passes"]}
              rows={(asArray(certification.designs) ?? []).map((design) => {
                const object = asObject(design) ?? {};
                return [
                  asString(object.design) ?? "—",
                  formatCount(numOrNull(object.campaigns)),
                  formatCount(numOrNull(object.failures)),
                  <code key="b">{asString(object.bound_upper_95) ?? "—"}</code>,
                  asString(object.bound_method) ?? "—",
                  <Verdict key="p" value={object.passes === true ? "pass" : "fail"} />,
                ];
              })}
            />
            <KeyValueList>
              <KeyValue label="Pooled (information only)">
                <code>{JSON.stringify(asObject(certification.pooled))}</code>
              </KeyValue>
            </KeyValueList>
          </>
        )}
      </Section>

      <Section title="Power" note="power — the pass rule at 1× MERNE.">
        {power === null ? (
          <p className="state state--none">The record states no <code>power</code>.</p>
        ) : (
          <>
            <KeyValueList>
              <KeyValue label="Pass at 1× MERNE">
                <Verdict value={power.pass_at_1x_merne === true ? "pass" : "fail"} />
              </KeyValue>
              <KeyValue label="CI method">{asString(power.ci_method)}</KeyValue>
              <KeyValue label="Runs per cell">{formatCount(numOrNull(power.runs_per_cell))}</KeyValue>
            </KeyValueList>
            <DataTable
              columns={["Planted (× MERNE)", "Horizon (days)", "Runs", "Recovery", "CI lower", "CI upper", "Pass rule applies"]}
              rows={(asArray(power.cells) ?? []).map((cell) => {
                const object = asObject(cell) ?? {};
                return [
                  <code key="p">{asString(object.planted_multiple_of_merne) ?? "—"}</code>,
                  formatCount(numOrNull(object.horizon_days)),
                  formatCount(numOrNull(object.runs)),
                  <code key="r">{asString(object.recovery) ?? "—"}</code>,
                  <code key="l">{asString(object.ci_lower) ?? "—"}</code>,
                  <code key="u">{asString(object.ci_upper) ?? "—"}</code>,
                  String(object.pass_rule_applies),
                ];
              })}
            />
          </>
        )}
      </Section>

      <Section title="Certified budget" note="certified_budget — the ceiling Phase 1 must match, not exceed.">
        {budget === null ? (
          <p className="state state--none">The record states no <code>certified_budget</code>.</p>
        ) : (
          <KeyValueList>
            {Object.entries(budget).map(([key, value]) => (
              <KeyValue label={key} key={key}>
                <code>{asString(value) ?? JSON.stringify(value)}</code>
              </KeyValue>
            ))}
          </KeyValueList>
        )}
      </Section>

      <Section title="Limitations">
        <GenericBlock value={limitations} />
      </Section>

      <SignOffs rows={signOffs} />

      {sItems !== null ? (
        <Section title={`Per-S-item evidence (${Object.keys(sItems).length})`} note="Where each plan §6.0 row is satisfied.">
          <DataTable
            columns={["Item", "Status", "Pointer"]}
            rows={Object.entries(sItems).map(([id, value]) => {
              const object = asObject(value) ?? {};
              return [
                <code key="id">{id}</code>,
                <Verdict key="s" value={object.status} />,
                <code key="p">{asString(object.pointer) ?? "—"}</code>,
              ];
            })}
          />
        </Section>
      ) : null}

      <Section title="Determinism">
        <GenericBlock value={record.determinism} />
      </Section>

      {asString(record.enduring_rule) !== null ? (
        <Section title="Enduring rule">
          <p className="rule">
            <q>{asString(record.enduring_rule)}</q>
          </p>
        </Section>
      ) : null}
    </>
  );
}

/* ---------------------------------------------------------------------------------- C0b */

function PartitionLockBody({ lock }: { lock: JsonObject }) {
  const regions = asArray(lock.regions) ?? [];
  const months = asArray(lock.months) ?? [];
  const evidence = asObject(lock.coverage_evidence);

  return (
    <>
      <div className="tiles">
        <StatTile label="First discovery date" value={<code>{asString(lock.first_discovery_date) ?? "—"}</code>} />
        <StatTile label="Market data cutoff" value={<code>{asString(lock.market_data_cutoff) ?? "—"}</code>} />
        <StatTile label="Panel months" value={formatCount(numOrNull(lock.panel_months))} />
        <StatTile label="Discovery blocks" value={formatCount(numOrNull(lock.discovery_blocks))} />
      </div>

      <KeyValueList>
        <KeyValue label="Method">{asString(lock.method)}</KeyValue>
        <KeyValue label="Matrix">
          <code>{asString(evidence?.matrix_path) ?? "—"}</code>{" "}
          <code title={asString(evidence?.matrix_sha256) ?? undefined}>{asString(evidence?.matrix_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Evidence projection SHA-256">
          <code>{asString(evidence?.evidence_projection_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Unclosed month slice">
          <code>{JSON.stringify(lock.unclosed_month_slice)}</code>
        </KeyValue>
      </KeyValueList>

      <DataTable
        columns={["Region", "Start", "End", "Days", "Months", "Panel months", "Joint instruments (min / median / max)"]}
        rows={regions.map((region) => {
          const object = asObject(region) ?? {};
          const joint = asObject(object.joint_instruments);
          return [
            asString(object.name) ?? "—",
            <code key="s">{asString(object.start) ?? "—"}</code>,
            <code key="e">{asString(object.end) ?? "—"}</code>,
            formatCount(numOrNull(object.days)),
            formatCount(numOrNull(object.months)),
            formatCount(numOrNull(object.panel_months)),
            <span key="j">
              {formatCount(numOrNull(joint?.min))} / <code>{asString(joint?.median) ?? "—"}</code> /{" "}
              {formatCount(numOrNull(joint?.max))}
            </span>,
          ];
        })}
      />

      <DataTable
        columns={["Month", "Jointly covered", "Instruments by feed"]}
        rows={months.map((month) => {
          const object = asObject(month) ?? {};
          return [
            <code key="m">{asString(object.month) ?? "—"}</code>,
            formatCount(numOrNull(object.jointly_covered)),
            <code key="f">{JSON.stringify(asObject(object.instruments_by_feed))}</code>,
          ];
        })}
      />
    </>
  );
}

function MerneBody({ merne }: { merne: JsonObject }) {
  const drag = asObject(merne.drag);
  const inputs = asObject(merne.inputs);
  const region = asObject(merne.discovery_region);

  return (
    <>
      <div className="tiles">
        <StatTile
          label="MERNE"
          value={<code>{asString(merne.merne_value) ?? "—"}</code>}
          note={asString(merne.merne_value_decimal) ?? undefined}
        />
        <StatTile
          label="Measured daily cost drag"
          value={<code>{asString(drag?.drag_daily) ?? "—"}</code>}
          note={asString(drag?.drag_daily_decimal) ?? undefined}
        />
        <StatTile
          label="Discovery region"
          value={
            <code>
              {asString(region?.first_day) ?? "—"} → {asString(region?.last_day) ?? "—"}
            </code>
          }
        />
        <StatTile
          label="Days covered"
          value={`${formatCount(numOrNull(drag?.days_covered))} / ${formatCount(numOrNull(drag?.region_days))}`}
        />
      </div>

      <KeyValueList>
        <KeyValue label="Rule">{asString(merne.rule)}</KeyValue>
        <KeyValue label="Exactness">{asString(merne.exactness)}</KeyValue>
        <KeyValue label="Drag definition">{asString(drag?.definition)}</KeyValue>
        <KeyValue label="Funding daily">
          <code>{asString(drag?.funding_daily) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Trading cost daily">
          <code>{asString(drag?.trading_cost_daily) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Input report">
          <code>{asString(inputs?.report_path) ?? "—"}</code>{" "}
          <code title={asString(inputs?.report_sha256) ?? undefined}>{asString(inputs?.report_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Input freeze">
          <code>{asString(inputs?.freeze_path) ?? "—"}</code>{" "}
          <code title={asString(inputs?.freeze_sha256) ?? undefined}>{asString(inputs?.freeze_sha256) ?? "—"}</code>
        </KeyValue>
        <KeyValue label="Calendar source">{asString(inputs?.calendar_source)}</KeyValue>
      </KeyValueList>
    </>
  );
}

/* ------------------------------------------------------------------------------ shared */

function SignOffs({ rows }: { rows: JsonValue[] }) {
  return (
    <Section title="Sign-off rows">
      {rows.length === 0 ? (
        <p className="state state--none">The record publishes no sign-off rows.</p>
      ) : (
        <DataTable
          columns={["Role", "Checklist / scope", "Signature"]}
          rows={rows.map((row) => {
            const object = asObject(row);
            const checklist = object?.checklist ?? object?.scope;
            return [
              <code key="r">{asString(object?.role) ?? "—"}</code>,
              <span key="c">{asString(checklist) ?? JSON.stringify(checklist ?? null)}</span>,
              <SignOffStatus
                key="s"
                signatureStatus={asString(object?.signature_status)}
                signedBy={asString(object?.signed_by) ?? asString(object?.name)}
                signedOn={asString(object?.signed_on_utc) ?? asString(object?.date)}
              />,
            ];
          })}
        />
      )}
    </Section>
  );
}

/** A faithful dump for blocks whose full shape is the record's business, not this panel's. */
function GenericBlock({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
    return <p className="state state--none">The record states nothing here.</p>;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <p className="state state--none">The record states an empty list here.</p>;
    return (
      <div className="exceptions">
        {value.map((item, index) => {
          const object = asObject(item);
          return (
            // eslint-disable-next-line react/no-array-index-key
            <details className="exception" key={index} open={value.length <= 4}>
              <summary className="exception__summary">
                <code className="exception__id">{asString(object?.id) ?? `#${index + 1}`}</code>
                <span className="exception__missing">
                  {asString(object?.missing_evidence) ?? asString(object?.statement) ?? asString(object?.gate) ?? ""}
                </span>
              </summary>
              <JsonDump value={item} />
            </details>
          );
        })}
      </div>
    );
  }
  return <JsonDump value={value} />;
}

function JsonDump({ value }: { value: unknown }) {
  const object = asObject(value);
  if (object === null) {
    return (
      <pre className="verbatim__pre">{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>
    );
  }
  return (
    <KeyValueList>
      {Object.entries(object).map(([key, item]) => (
        <KeyValue label={key} key={key}>
          {typeof item === "string" || typeof item === "number" || typeof item === "boolean" ? (
            <span className="prose">{String(item)}</span>
          ) : (
            <code>{JSON.stringify(item)}</code>
          )}
        </KeyValue>
      ))}
    </KeyValueList>
  );
}

function renderList(value: unknown) {
  const list = asArray(value);
  if (list === null || list.length === 0) return <span className="value--absent">none</span>;
  return (
    <span className="inline-tags">
      {list.map((item, index) => (
        // eslint-disable-next-line react/no-array-index-key
        <code className="tag" key={index}>
          {asString(item) ?? String(item)}
        </code>
      ))}
    </span>
  );
}

function numOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
