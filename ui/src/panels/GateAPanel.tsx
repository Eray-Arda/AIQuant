/**
 * Panel 2 — Gate A (Phase 0A closure).
 *
 * Renders `reports/gate_a/gate_a.json` and nothing else. Every string below comes from the
 * record; the only transformation anywhere is layout.
 *
 * The record is UNSIGNED by design. `record_status` is `awaiting_controller_signature`, every
 * `sign_offs[].signature_status` is the const `CONTROLLER-SIGNOFF-REQUIRED` with a null name
 * and date, and `decision.signed_by_controller` is `false`. This panel renders those facts and
 * never presents a row as signed.
 */
import { asArray, asObject, asString, get, scalarText, type JsonObject, type JsonValue } from "../artifacts/types";
import { ArtifactSection, DataTable, KeyValue, KeyValueList, PanelShell, Section, StatTile } from "../components/Panel";
import { Rule, SignOffStatus, Verdict } from "../components/Status";
import { formatCount } from "../format/datetime";

export function GateAPanel() {
  return (
    <PanelShell
      title="Gate A — Phase 0A closure"
      contract="The equity-validation gate: verdicts A1/A2/A3, the engine verdict, the decision, every open exception, the record-local limitations and the sign-off rows. Rendered from reports/gate_a/gate_a.json."
    >
      <ArtifactSection
        id="gate_a_record"
        hint="Produced by `make gate-a`. The record is written by the builder and carries CONTROLLER-SIGNOFF-REQUIRED until the controller signs it."
      >
        {(artifact) => (asObject(artifact.body) === null ? <Malformed /> : <GateABody record={asObject(artifact.body) as JsonObject} />)}
      </ArtifactSection>
    </PanelShell>
  );
}

function Malformed() {
  return <p className="state state--error">The artifact was served but is not a JSON object.</p>;
}

function GateABody({ record }: { record: JsonObject }) {
  const ledger = asObject(record.gate_ledger);
  const decision = asObject(record.decision);
  const conclusions = asObject(record.conclusions);
  const engine = asObject(conclusions?.engine_pass);
  const exceptions = asArray(record.exceptions) ?? [];
  const registerRows = exceptions.filter((item) => get(item, "register_row") === true);
  const localRows = exceptions.filter((item) => get(item, "register_row") === false);
  const limitations = asObject(record.limitations);
  const signOffs = asArray(record.sign_offs) ?? [];
  const determinism = asObject(record.determinism);
  const sourceManifest = asObject(record.source_manifest);

  return (
    <>
      <Section title="Record status">
        <div className="tiles">
          <StatTile label="Record status" value={<code>{asString(record.record_status) ?? "—"}</code>} />
          <StatTile label="Phase" value={<code>{asString(record.phase) ?? "—"}</code>} />
          <StatTile
            label="Signed by controller"
            value={<Verdict value={decision?.signed_by_controller === true ? "SIGNED" : "CONTROLLER-SIGNOFF-REQUIRED"} />}
            note="decision.signed_by_controller"
          />
          <StatTile label="Schema version" value={<code>{scalarText(record.schema_version) ?? "—"}</code>} />
        </div>
        {determinism !== null ? (
          <KeyValueList>
            <KeyValue label="Regeneration SHA-256" title="Digest of the record excluding its own determinism block — a reproducibility fingerprint, not the file digest.">
              <code>{asString(determinism.regeneration_sha256) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="Bit-identical">{String(determinism.bit_identical)}</KeyValue>
            <KeyValue label="Content assertions passed">{String(determinism.content_assertions_passed)}</KeyValue>
            {asString(determinism.note) !== null ? <KeyValue label="Note">{asString(determinism.note)}</KeyValue> : null}
          </KeyValueList>
        ) : null}
      </Section>

      <Section title="Decision">
        {decision === null ? (
          <Missing label="decision" />
        ) : (
          <>
            <KeyValueList>
              <KeyValue label="Outcome">
                <code className="value__text">{asString(decision.outcome) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="A rows with an open exception">
                {renderStringList(decision.a_rows_with_an_open_exception)}
              </KeyValue>
              <KeyValue label="decision_if_missing triggered">
                {renderStringList(decision.decision_if_missing_triggered)}
              </KeyValue>
              <KeyValue label="Insufficient-evidence rule">{asString(decision.insufficient_evidence_rule)}</KeyValue>
              <KeyValue label="Reproducibility rule">{asString(decision.reproducibility_rule)}</KeyValue>
            </KeyValueList>
            {asString(decision.outcome_basis) !== null ? (
              <details className="disclosure">
                <summary>Outcome basis</summary>
                <p className="prose">{asString(decision.outcome_basis)}</p>
              </details>
            ) : null}
          </>
        )}
      </Section>

      <Section title="Gate ledger — A1 / A2 / A3">
        <div className="ledger">
          {(["a1", "a2", "a3"] as const).map((key) => (
            <LedgerRow key={key} id={key.toUpperCase()} row={asObject(ledger?.[key])} />
          ))}
        </div>
      </Section>

      <Section title="Engine verdict" note="conclusions.engine_pass">
        {engine === null ? (
          <Missing label="conclusions.engine_pass" />
        ) : (
          <>
            <StatTile label="Engine" value={<Verdict value={engine.verdict} />} note={asString(engine.requirement)} />
            <KeyValueList>
              <KeyValue label="Tolerance source">{asString(engine.tolerance_source)}</KeyValue>
              <KeyValue label="Verdict basis">{asString(engine.verdict_basis)}</KeyValue>
            </KeyValueList>
            {renderConditions(engine.conditions)}
          </>
        )}
      </Section>

      <Section title="Exceptions — the register rows (E1–E5)">
        <p className="section__note">
          These are the rows of <code>docs/exceptions.md</code> as the record publishes them (<code>register_row: true</code>).
          Every one carries <code>on_page_one: true</code>.
        </p>
        {renderExceptions(registerRows)}
      </Section>

      <Section title="Record-local limitations (L-*)">
        <p className="section__note">
          Named <code>L-*</code> and published with <code>register_row: false</code>: these are limitations OF THIS RECORD, not
          rows of the project register.
        </p>
        {renderExceptions(localRows)}
      </Section>

      <Section title="Limitations stated by the record">
        {limitations === null ? <Missing label="limitations" /> : <Limitations limitations={limitations} />}
      </Section>

      <Section title="Sign-off rows">
        {signOffs.length === 0 ? (
          <Missing label="sign_offs" />
        ) : (
          <DataTable
            columns={["Role", "Scope", "Evidence", "Signature"]}
            rows={signOffs.map((row) => {
              const object = asObject(row);
              const evidence = asArray(object?.evidence) ?? [];
              return [
                <code key="role">{asString(object?.role) ?? "—"}</code>,
                asString(object?.scope) ?? "—",
                <ul className="inline-list" key="evidence">
                  {evidence.map((item, index) => (
                    // eslint-disable-next-line react/no-array-index-key
                    <li key={index}>{asString(item) ?? ""}</li>
                  ))}
                </ul>,
                <SignOffStatus
                  key="sig"
                  signatureStatus={asString(object?.signature_status)}
                  signedBy={asString(object?.signed_by)}
                  signedOn={asString(object?.signed_on_utc)}
                />,
              ];
            })}
          />
        )}
      </Section>

      {asString(record.enduring_rule) !== null ? (
        <Section title="Enduring rule">
          <Rule>
            <q>{asString(record.enduring_rule)}</q>
          </Rule>
        </Section>
      ) : null}

      <Section title="Prohibited claims">
        {renderProhibitedClaims(asArray(record.prohibited_claims) ?? [])}
      </Section>

      <Section title="Source manifest (abridged)">
        {sourceManifest === null ? (
          <Missing label="source_manifest" />
        ) : (
          <KeyValueList>
            <KeyValue label="Code commit">
              <code>{asString(sourceManifest.code_commit) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="Code source SHA-256">
              <code>{asString(sourceManifest.code_source_sha256) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="Python">{asString(sourceManifest.python_version)}</KeyValue>
            <KeyValue label="Calibration spec">
              <code>{asString(get(sourceManifest, "calibration_spec.status")) ?? "—"}</code>{" "}
              <code>{asString(get(sourceManifest, "calibration_spec.canonical_sha256")) ?? "—"}</code>
            </KeyValue>
            <KeyValue label="Equity release">{asString(get(sourceManifest, "equity_release.version")) ?? "—"}</KeyValue>
            <KeyValue label="SEC submissions">
              {formatCount(Number(get(sourceManifest, "sec_submissions.ciks")))} CIKs ·{" "}
              {String(get(sourceManifest, "sec_submissions.complete"))}
            </KeyValue>
          </KeyValueList>
        )}
      </Section>
    </>
  );
}

function LedgerRow({ id, row }: { id: string; row: JsonObject | null }) {
  if (row === null) {
    return (
      <div className="ledger__row">
        <div className="ledger__head">
          <span className="ledger__id">{id}</span>
          <Missing label={`gate_ledger.${id.toLowerCase()}`} />
        </div>
      </div>
    );
  }
  const narrow = asArray(row.narrow_exceptions) ?? [];
  const evidence = asArray(row.evidence) ?? [];
  return (
    <div className="ledger__row">
      <div className="ledger__head">
        <span className="ledger__id">{id}</span>
        <Verdict value={row.verdict} />
        {row.decision_if_missing_triggered === true ? (
          <span className="chip chip--fail">decision_if_missing TRIGGERED</span>
        ) : (
          <span className="chip chip--neutral">decision_if_missing not triggered</span>
        )}
      </div>
      <div className="ledger__gate">{asString(row.gate)}</div>
      <KeyValueList>
        <KeyValue label="Required evidence">{asString(row.required_evidence)}</KeyValue>
        <KeyValue label="Decision if missing">{asString(row.decision_if_missing)}</KeyValue>
        <KeyValue label="Verdict basis">{asString(row.verdict_basis)}</KeyValue>
        <KeyValue label="Narrow exceptions">
          {narrow.length === 0 ? "none" : renderStringList(narrow)}
        </KeyValue>
        <KeyValue label="Evidence">
          <ul className="inline-list">
            {evidence.map((item, index) => {
              const object = asObject(item);
              return (
                // eslint-disable-next-line react/no-array-index-key
                <li key={index}>
                  <span className="chip chip--neutral">{asString(object?.kind) ?? "?"}</span>{" "}
                  <code>{asString(object?.pointer) ?? ""}</code>
                </li>
              );
            })}
          </ul>
        </KeyValue>
      </KeyValueList>
    </div>
  );
}

function renderConditions(value: unknown) {
  const conditions = asArray(value);
  if (conditions === null || conditions.length === 0) return null;
  return (
    <DataTable
      columns={["Condition", "Requirement", "Evidence"]}
      rows={conditions.map((condition) => {
        const object = asObject(condition);
        const evidence = asArray(object?.evidence) ?? [];
        return [
          <code key="id">{asString(object?.id) ?? "—"}</code>,
          asString(object?.requirement) ?? "—",
          <ul className="inline-list" key="ev">
            {evidence.map((item, index) => (
              // eslint-disable-next-line react/no-array-index-key
              <li key={index}>
                <span className="chip chip--neutral">{asString(get(item, "kind")) ?? "?"}</span>{" "}
                <code>{asString(get(item, "pointer")) ?? ""}</code>
              </li>
            ))}
          </ul>,
        ];
      })}
    />
  );
}

function renderExceptions(rows: JsonValue[]) {
  if (rows.length === 0) {
    return <p className="state state--none">The record publishes no rows of this kind.</p>;
  }
  return (
    <div className="exceptions">
      {rows.map((row) => {
        const object = asObject(row);
        const id = asString(object?.id) ?? "?";
        return (
          <details className="exception" key={id} open>
            <summary className="exception__summary">
              <code className="exception__id">{id}</code>
              <span className="exception__missing">{asString(object?.missing_evidence)}</span>
              <span className="exception__dates">
                opened {asString(object?.opened_on) ?? "—"}
                {asString(object?.closed_on) !== null ? ` · closed ${asString(object?.closed_on)}` : " · open"}
              </span>
            </summary>
            <KeyValueList>
              <KeyValue label="Claim prevented">{asString(object?.claim_prevented)}</KeyValue>
              <KeyValue label="Work still permitted">{asString(object?.work_still_permitted)}</KeyValue>
              <KeyValue label="Fallback">{asString(object?.fallback)}</KeyValue>
              <KeyValue label="Closure condition">{asString(object?.closure_condition)}</KeyValue>
              <KeyValue label="Gate / WP">{asString(object?.gate_wp)}</KeyValue>
              <KeyValue label="Source">
                <code>{asString(object?.source) ?? "—"}</code>
              </KeyValue>
              <KeyValue label="Closure evidence">{asString(object?.closure_evidence) ?? "none recorded"}</KeyValue>
            </KeyValueList>
          </details>
        );
      })}
    </div>
  );
}

function Limitations({ limitations }: { limitations: JsonObject }) {
  const entries = Object.entries(limitations);
  return (
    <KeyValueList>
      {entries.map(([key, value]) => (
        <KeyValue label={key} key={key}>
          {value === false ? (
            <span className="chip chip--warn">false</span>
          ) : typeof value === "string" ? (
            <span className="prose">{value}</span>
          ) : (
            <code>{JSON.stringify(value)}</code>
          )}
        </KeyValue>
      ))}
    </KeyValueList>
  );
}

function renderProhibitedClaims(rows: JsonValue[]) {
  if (rows.length === 0) {
    return <p className="state state--none">The record publishes no prohibited claims.</p>;
  }
  return (
    <div className="claims">
      {rows.map((row, index) => {
        const object = asObject(row);
        return (
          <div className="claim" key={asString(object?.id) ?? index}>
            <span className="chip chip--fail">{asString(object?.id) ?? "?"}</span>
            <span className="claim__text">{asString(object?.statement) ?? ""}</span>
            <span className="claim__authority">{asString(object?.authority) ?? ""}</span>
          </div>
        );
      })}
    </div>
  );
}

function renderStringList(value: unknown) {
  const list = asArray(value);
  if (list === null || list.length === 0) return <span className="value--absent">none</span>;
  return (
    <span className="inline-tags">
      {list.map((item, index) => (
        // eslint-disable-next-line react/no-array-index-key
        <code key={index} className="tag">
          {asString(item) ?? String(item)}
        </code>
      ))}
    </span>
  );
}

function Missing({ label }: { label: string }) {
  return <p className="state state--none">The record states no <code>{label}</code>.</p>;
}
