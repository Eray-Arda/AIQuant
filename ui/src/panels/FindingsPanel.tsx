/**
 * Findings — what the programme has promoted, shortlisted, and what the holdout said.
 *
 * Everything here is derived from a record (a registry row, a campaign record, the Gate C record).
 * Nothing is recomputed.
 *
 * The panel's most important job is to keep THREE different absences apart, because the repository
 * genuinely lacks three of the things it is about and each is missing for its own reason:
 *
 *  1. the **holdout receipt** is not a file at all — it is a registry row, so it is read from the
 *     registry, and "no rows" means no read has been recorded (which is CORRECT for Phase 0C, where
 *     the real holdout is never read);
 *  2. the **shortlist freeze record** (P3) is declared in the plan with no writer and no path — the
 *     families it would freeze are published inside each campaign record instead;
 *  3. the **Phase-1 / discovery record** (P6) is declared with no builder, no path and no schema.
 *
 * Rendering all three as one "not produced yet" would be the exact failure this console exists to
 * prevent.
 */
import { AbsentBlock, ConsoleHead, Field, Fields, NotStated, SourceLine, StateChip } from "../components/ConsoleStates";
import { PanelShell, Section } from "../components/Panel";
import type { FindingsPayload } from "../console/types";
import { useConsole } from "../console/useConsole";
import { DslSource } from "../dsl/DslSource";
import { formatInteger } from "../format/numbers";

export function FindingsPanel() {
  const findings = useConsole<FindingsPayload>("/findings");
  const payload = findings.data;

  return (
    <PanelShell
      title="Findings — what survived"
      contract="Promoted candidates come from the registry's own state; the shortlist comes from each campaign record; the holdout verdict comes from the sealed boundary's receipt rows. Nothing on this page is recomputed, and each missing record is reported with its own reason."
    >
      <ConsoleHead
        endpoint="/console/findings"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={findings.loading}
        error={findings.error}
        pollMs={0}
        onRefresh={findings.refresh}
      />

      {payload === null ? null : (
        <>
          <Section title="Sources">
            <SourceLine label="the registry" source={payload.sources.registry} />
            <SourceLine label="the campaign records" source={payload.sources.campaigns_source} />
            {!payload.sources.registry_available ? (
              <p className="state state--none">
                The registry is not readable ({payload.sources.registry_reason}), so the promoted candidates and the
                holdout receipt cannot be shown — which is different from showing none.
              </p>
            ) : null}
            {!payload.sources.campaigns_available ? (
              <p className="state state--none">
                The campaign records are not readable ({payload.sources.campaigns_reason}), so the shortlist cannot be
                shown.
              </p>
            ) : null}
          </Section>

          <Section
            title={`Promoted candidates (${formatInteger(payload.promoted.count)})`}
            note={
              payload.promoted.source === null
                ? "The registry is not readable, so no promotion can be derived."
                : `Derived from ${payload.promoted.source}. A candidate is promoted when the frozen decision function puts it in ${payload.promoted.states.join(", ")} — a critic's verdict can never do so (PD54).`
            }
          >
            {payload.promoted.candidates.length === 0 ? (
              <p className="state state--none">
                No candidate is in a promotion state. Under a complete null this is the expected result — the system
                working, not a failure.
              </p>
            ) : (
              payload.promoted.candidates.map((candidate) => (
                <div className="finding" key={candidate.attempt_id}>
                  <div className="finding__head">
                    <code>{candidate.attempt_id}</code>
                    <strong>{candidate.family ?? "family not stated"}</strong>
                    <StateChip state={candidate.state} />
                  </div>
                  <Fields>
                    <Field label="Campaign">
                      <code>{candidate.campaign_id}</code>
                    </Field>
                    <Field label="Recorded (UTC)">{candidate.created_at_utc}</Field>
                    <Field label="Canonical hash">
                      {candidate.canonical_hash === null ? (
                        <NotStated what="a canonical hash" />
                      ) : (
                        <code>{candidate.canonical_hash}</code>
                      )}
                    </Field>
                    <Field label="Gate values">
                      {candidate.gate_values === null ? (
                        <NotStated what="gate values" />
                      ) : (
                        candidate.gate_values.map((gate) => `${gate.gate}: ${gate.verdict}`).join(" · ")
                      )}
                    </Field>
                  </Fields>
                  {candidate.canonical_dsl === null ? (
                    <NotStated what="a DSL source for this candidate" />
                  ) : (
                    <DslSource text={candidate.canonical_dsl} expectedHash={candidate.canonical_hash} />
                  )}
                </div>
              ))
            )}
          </Section>

          <Section
            title="The shortlist"
            note="Read from each campaign record's own frozen_families / held_families and its shortlist_cap stage row. The plan's P3 declares a standalone freeze RECORD; no writer or path for one exists yet, so the record's own fields are the authority here."
          >
            {payload.shortlist.length === 0 ? (
              <p className="state state--none">
                No campaign record states a shortlist. Either no campaign has run, or the records file is not being read
                — the Sources section above says which.
              </p>
            ) : (
              payload.shortlist.map((entry) => (
                <div className="finding" key={`${entry.campaign_id}-shortlist`}>
                  <div className="finding__head">
                    <code>{entry.campaign_id}</code>
                    <span className="chip chip--none">cap {entry.cap} families</span>
                  </div>
                  <Fields>
                    <Field label="Frozen families">
                      {entry.frozen_families === null ? (
                        <NotStated what="frozen families" />
                      ) : entry.frozen_families.length === 0 ? (
                        <>an empty list — this campaign froze no family</>
                      ) : (
                        entry.frozen_families.map((family) => (
                          <code className="candidate__link" key={family}>
                            {family}
                          </code>
                        ))
                      )}
                    </Field>
                    <Field label="Held by the cap">
                      {entry.held_for_shortlist_cap === null ? (
                        <NotStated what="a held count" />
                      ) : (
                        <>
                          {formatInteger(entry.held_for_shortlist_cap)}
                          <span className="kv__note"> reason recorded as {entry.shortlist_reason}</span>
                        </>
                      )}
                    </Field>
                    <Field label="Families reaching the cap">
                      {entry.frozen_families_count === null ? (
                        <NotStated what="a frozen-family count" />
                      ) : (
                        formatInteger(entry.frozen_families_count)
                      )}
                    </Field>
                  </Fields>
                </div>
              ))
            )}
          </Section>

          <Section
            title="The holdout"
            note="The sealed boundary records each holdout read as a holdout_access_receipt ROW in the registry and a holdout_access/exposed event — there is no receipt file. Phase 0C never reads the real holdout (PD51)."
          >
            <div className="tallies">
              <span className="tally">
                <span className="tally__value">{formatInteger(payload.holdout.recorded_reads)}</span>
                <span className="tally__label">reads recorded</span>
              </span>
              <span className="tally">
                <span className="tally__value">{formatInteger(payload.holdout.exposure_events.length)}</span>
                <span className="tally__label">exposure events</span>
              </span>
              <span className="tally">
                <span className="tally__value">
                  <span className={`chip chip--${payload.holdout.status === "never_used" ? "none" : "warn"}`}>
                    {payload.holdout.status}
                  </span>
                </span>
                <span className="tally__label">status, from the record</span>
              </span>
            </div>
            <p className="section__note">{payload.holdout.status_basis}</p>
            {payload.holdout.never_used_reason !== null ? (
              <p className="section__note">{payload.holdout.never_used_reason}</p>
            ) : null}
            {payload.holdout.receipts.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">#</th>
                      <th scope="col">holdout</th>
                      <th scope="col">freeze</th>
                      <th scope="col">artefact</th>
                      <th scope="col">sha256</th>
                      <th scope="col">written</th>
                    </tr>
                  </thead>
                  <tbody>
                    {payload.holdout.receipts.map((receipt) => (
                      <tr key={receipt.access_id}>
                        <td>{receipt.access_index}</td>
                        <td>
                          <code>{receipt.holdout_id}</code>
                        </td>
                        <td>
                          <code>{receipt.freeze_id}</code>
                        </td>
                        <td>
                          <code>{receipt.artefact_path}</code>
                        </td>
                        <td>
                          <code>{receipt.artefact_sha256.slice(0, 16)}…</code>
                        </td>
                        <td>{receipt.written_at}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </Section>

          <Section title="The discovery record">
            {payload.discovery_record === null ? (
              <AbsentBlock
                headline="Not produced — and not yet defined"
                lines={payload.absent
                  .filter((entry) => entry.authority.includes("P6"))
                  .map((entry) => `${entry.what}: ${entry.reason} (${entry.authority}).`)}
              />
            ) : (
              <>
                <SourceLine label="the discovery record" source={null} extra={<code>{payload.discovery_record.path}</code>} />
                <pre className="verbatim__pre">{JSON.stringify(payload.discovery_record.body, null, 2)}</pre>
              </>
            )}
          </Section>

          <Section
            title="Records the console looked for and did not find"
            note="Each absence has its own reason. The console reports the reason rather than a generic empty state, and it never invents a path that no writer produces."
          >
            <ul className="list">
              {payload.absent.map((entry) => (
                <li key={entry.what}>
                  <span className="chip chip--warn">declared, not built</span> <strong>{entry.what}</strong>
                  <div className="section__note">{entry.reason}</div>
                  {entry.where_the_data_is !== null ? (
                    <div className="section__note">
                      Where the data actually is: <code>{entry.where_the_data_is}</code>
                    </div>
                  ) : null}
                  <div className="section__note">Authority: {entry.authority}</div>
                </li>
              ))}
            </ul>
          </Section>
        </>
      )}
    </PanelShell>
  );
}
