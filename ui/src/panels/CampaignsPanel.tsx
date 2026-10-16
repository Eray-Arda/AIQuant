/**
 * Campaigns — the C6 campaign records, and the Gate C record they certify.
 *
 * Two sources, each in its own section, and neither is mixed into the other:
 *
 *  - the **campaign records** (`--records-out`, a top-level JSON array). `make calibrate` writes no
 *    file unless that flag is given, so the panel's default is the documented convention
 *    `data/reports/campaigns/records.json` and the service's `--records-path` overrides it. An
 *    absent file is reported as absent, with the command that would produce it.
 *  - the **Gate C record** at `reports/gate_c/gate_c.json`. It does not exist yet: the real command
 *    refuses with `SPEC_NOT_FROZEN` while the spec is `DRAFT_v1`, and `reports/gate_c/README.md` is
 *    explicit that no placeholder may be mistaken for a record. The panel therefore shows which of
 *    the schema's 21 required properties are present, which is `0 of 21` today.
 *
 * The `critic` block is the C6-R15 propose-stage filter: `reviewed` / `accepted` / `refused`, the
 * per-check refusal counts, and the per-proposal board. A record written before the filter was
 * wired carries no `critic` key at all, and the panel says exactly that instead of showing zeros.
 */
import { AbsentBlock, ConsoleHead, Field, Fields, NotStated, SourceLine, StateChip } from "../components/ConsoleStates";
import { PanelShell, Section } from "../components/Panel";
import type { CampaignStage, CampaignSummary, CampaignsPayload, CriticBlock } from "../console/types";
import { useConsole } from "../console/useConsole";
import { formatInteger } from "../format/numbers";

export function CampaignsPanel() {
  const campaigns = useConsole<CampaignsPayload>("/campaigns");
  const payload = campaigns.data;
  const records = payload?.records;
  const gateC = payload?.gate_c;

  return (
    <PanelShell
      title="Campaigns — what the search ran, and what it cost"
      contract="Campaign records come from the file `make calibrate --records-out` writes; the Gate C record comes from reports/gate_c/gate_c.json. Every count is the record's own; the console derives nothing across campaigns."
    >
      <ConsoleHead
        endpoint="/console/campaigns"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={campaigns.loading}
        error={campaigns.error}
        pollMs={0}
        onRefresh={campaigns.refresh}
      />

      {records !== undefined && !records.available ? (
        <Section title="Campaign records">
          <AbsentBlock
            headline={records.reason === "absent" ? "No campaign-records file at this path" : "The campaign-records file could not be read"}
            lines={[
              `Looked at ${records.path}.`,
              records.error ?? "",
              records.default_path_note ?? "",
              "The records file is written only when the runner is asked for it: `uv run python -m aiquant.campaigns.cli --command calibrate --records-out <path>`. Its --out-dir is the world-table root, not a records file, so no file appears without that flag.",
              "No campaign is shown because none was recorded — this is not a run with zero campaigns.",
            ]}
          />
        </Section>
      ) : null}

      {records?.available ? (
        <Section title={`Campaign records (${formatInteger(records.count)})`}>
          <SourceLine label="the campaign records" source={records.source} />

          {records.invalid.length > 0 ? (
            <ul className="list">
              {records.invalid.map((entry) => (
                <li key={entry}>
                  <span className="chip chip--fail">unusable record</span> {entry}
                </li>
              ))}
            </ul>
          ) : null}

          {records.records.map((record) => (
            <CampaignCard key={record.campaign_id ?? JSON.stringify(record.campaign_seed)} record={record} />
          ))}
        </Section>
      ) : null}

      {gateC !== undefined ? (
        <Section title="The Gate C record">
          {!gateC.available ? (
            <AbsentBlock
              headline="The Gate C record has not been produced"
              lines={[
                `Looked at ${gateC.path}.`,
                gateC.error ?? "",
                `reports/gate_c/README.md sets the rule: a failed or missing gate is reported, never faked, and no placeholder may be mistaken for a record. The real command refuses with SPEC_NOT_FROZEN while specs/search_spec.yaml is DRAFT_v1.`,
                `Of the schema's ${gateC.required.length} required top-level properties, this file states ${formatInteger(0)} because the file does not exist.`,
              ]}
            />
          ) : (
            <>
              <SourceLine label="the Gate C record" source={gateC.source} />
              <div className="tallies">
                <span className="tally">
                  <span className="tally__value">{formatInteger(gateC.present_properties.length)}</span>
                  <span className="tally__label">required properties present</span>
                </span>
                <span className="tally">
                  <span className="tally__value">{formatInteger(gateC.missing_properties.length)}</span>
                  <span className="tally__label">required properties missing</span>
                </span>
              </div>

              {gateC.missing_properties.length > 0 ? (
                <p className="state state--error">
                  <strong>These required properties are absent:</strong> {gateC.missing_properties.join(", ")}
                </p>
              ) : null}

              <Fields>
                <Field label="Status">{gateC.status ?? <NotStated what="a status" />}</Field>
                <Field label="Spec">
                  {gateC.spec === null ? (
                    <NotStated what="a spec identity" />
                  ) : (
                    <code>
                      {gateC.spec.path} · {gateC.spec.status}
                    </code>
                  )}
                </Field>
                <Field label="Code commit">
                  {gateC.code_commit === null ? <NotStated what="a code commit" /> : <code>{gateC.code_commit}</code>}
                </Field>
                <Field label="Campaigns reaching the primary test">
                  {gateC.campaigns_reaching_primary_test === null ? (
                    <NotStated what="that count" />
                  ) : (
                    formatInteger(gateC.campaigns_reaching_primary_test)
                  )}
                </Field>
                <Field label="Runtime and cost ([G p.32])">
                  {gateC.runtime_and_cost === null ? (
                    <NotStated what="a runtime/cost block" />
                  ) : (
                    <>
                      {gateC.runtime_and_cost.runtime_hours} h
                      <span className="kv__note"> — {gateC.runtime_and_cost.cost_note}</span>
                    </>
                  )}
                </Field>
                <Field label="Certified budget">
                  {gateC.certified_budget === null ? (
                    <NotStated what="a certified budget" />
                  ) : (
                    <code>{JSON.stringify(gateC.certified_budget)}</code>
                  )}
                </Field>
                <Field label="Determinism">
                  {gateC.determinism === null ? (
                    <NotStated what="a determinism block" />
                  ) : (
                    <code>{JSON.stringify(gateC.determinism)}</code>
                  )}
                </Field>
              </Fields>

              <details className="dsl__more">
                <summary>Required properties ({gateC.required.length})</summary>
                <ul className="list">
                  {gateC.required.map((key) => (
                    <li key={key}>
                      <span className={`chip chip--${gateC.present_properties.includes(key) ? "pass" : "fail"}`}>
                        {gateC.present_properties.includes(key) ? "present" : "missing"}
                      </span>{" "}
                      <code>{key}</code>
                    </li>
                  ))}
                </ul>
              </details>
            </>
          )}
        </Section>
      ) : null}
    </PanelShell>
  );
}

function CampaignCard({ record }: { record: CampaignSummary }) {
  return (
    <section className="campaign">
      <header className="campaign__head">
        <div>
          <code className="candidate__id">{record.campaign_id ?? "campaign id not stated"}</code>
          <span className="candidate__family">
            {record.design === null ? <NotStated what="a design" /> : <strong>{record.design}</strong>}
          </span>
        </div>
        <div className="candidate__state">
          <span className={`chip chip--${record.reached_primary_test ? "pass" : "none"}`}>
            {record.reached_primary_test ? "reached the primary test" : "did not reach the primary test"}
          </span>
        </div>
      </header>

      <Fields>
        <Field label="World">
          {record.world_id === null ? <NotStated what="a world" /> : <code>{record.world_id}</code>}
        </Field>
        <Field label="Campaign seed">
          {record.campaign_seed === null ? <NotStated what="a seed" /> : <code>{record.campaign_seed}</code>}
        </Field>
        <Field label="Scale">
          {record.scale === null ? <NotStated what="a scale" /> : <code>{record.scale}</code>}
        </Field>
        <Field label="Promotion">
          {record.promotion === null ? (
            <NotStated what="a promotion block" />
          ) : (
            <>
              <span className={`chip chip--${(record.promotion.R_b ?? 0) > 0 ? "warn" : "none"}`}>
                R_b = {record.promotion.R_b ?? "not stated"}
              </span>{" "}
              <span className="chip chip--none">I_b = {record.promotion.I_b ?? "not stated"}</span>
              {record.promotion.final_decision_reason !== null ? (
                <span className="kv__note"> final_decision: {record.promotion.final_decision_reason}</span>
              ) : null}
            </>
          )}
        </Field>
        <Field label="Frozen families">
          {record.frozen_families === null ? (
            <NotStated what="frozen families" />
          ) : record.frozen_families.length === 0 ? (
            <>an empty list</>
          ) : (
            record.frozen_families.join(", ")
          )}
        </Field>
        <Field label="Proposer">
          <span className="kv__note">
            {record.proposer_policy_version ?? "not stated"}
            {record.proposer_seed_reason !== null ? ` · seed: ${record.proposer_seed_reason}` : ""}
            {record.prompt_hash_reason !== null ? ` · prompt_hash: ${record.prompt_hash_reason}` : ""}
          </span>
        </Field>
      </Fields>

      <CriticSection critic={record.critic} version={record.critic_version} />

      <StageTable stages={record.stages} />

      {record.candidate_level_pass_rates !== null && record.candidate_level_pass_rates.length > 0 ? (
        <details className="dsl__more">
          <summary>Candidate-level pass rates ({record.candidate_level_pass_rates.length})</summary>
          <p className="dsl__note">
            Each rate carries its OWN denominator. A rate over an empty denominator is null with a reason — never{" "}
            <code>0/0</code> and never a zero.
          </p>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">gate</th>
                  <th scope="col">reached</th>
                  <th scope="col">passed</th>
                  <th scope="col">rate</th>
                </tr>
              </thead>
              <tbody>
                {record.candidate_level_pass_rates.map((row) => (
                  <tr key={row.gate}>
                    <td>
                      <code>{row.gate}</code>
                    </td>
                    <td>{formatInteger(row.reached)}</td>
                    <td>{formatInteger(row.passed)}</td>
                    <td>
                      {row.rate === null ? (
                        <NotStated what="a rate" reason={row.null_reason} />
                      ) : (
                        <code>{row.rate}</code>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}

      <RuntimeCost record={record} />
    </section>
  );
}

/** The `critic` block (C6-R15): the propose-stage filter's own record. */
function CriticSection({ critic, version }: { critic: CriticBlock | null; version: string | null }) {
  return (
    <div className="critic">
      <h4 className="job__subhead">
        The critic block{" "}
        {version !== null ? <span className="kv__note">· {version}</span> : null}
      </h4>
      {critic === null ? (
        <p className="state state--none">
          The record states no critic block. This is the block the propose-stage filter writes (C6-R15); a record produced
          before the filter was wired has no such key, and the console shows that rather than a zero.
        </p>
      ) : (
        <>
          <div className="tallies">
            <span className="tally">
              <span className="tally__value">{formatInteger(critic.reviewed)}</span>
              <span className="tally__label">reviewed</span>
            </span>
            <span className="tally">
              <span className="tally__value">
                <span className="chip chip--pass">{formatInteger(critic.accepted)}</span>
              </span>
              <span className="tally__label">accepted</span>
            </span>
            <span className="tally">
              <span className="tally__value">
                <span className="chip chip--warn">{formatInteger(critic.refused)}</span>
              </span>
              <span className="tally__label">refused</span>
            </span>
          </div>
          <p className="section__note">
            The critic is a propose-stage FILTER: a refused proposal is dropped before the pipeline sees it, and never
            evaluated. Its verdicts cannot promote — the frozen decision function remains the only thing that does
            (PD54), so <code>overrides_promotion</code> is false by construction, not by convention.
          </p>
          {critic.refused_per_check !== null && Object.keys(critic.refused_per_check).length > 0 ? (
            <ul className="list">
              {Object.entries(critic.refused_per_check).map(([check, count]) => (
                <li key={check}>
                  <span className="chip chip--warn">{formatInteger(count)}</span> <code>{check}</code>
                </li>
              ))}
            </ul>
          ) : null}
          {critic.board !== null && critic.board.length > 0 ? (
            <details className="dsl__more">
              <summary>The board ({critic.board.length} reviewed proposal{critic.board.length === 1 ? "" : "s"})</summary>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">attempt</th>
                      <th scope="col">family</th>
                      <th scope="col">variant</th>
                      <th scope="col">verdict</th>
                      <th scope="col">failed checks</th>
                      <th scope="col">detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {critic.board.map((row) => (
                      <tr key={`${row.attempt_id}-${row.variant}`}>
                        <td>
                          <code>{row.attempt_id}</code>
                        </td>
                        <td>{row.family}</td>
                        <td>{row.variant}</td>
                        <td>
                          <span className={`chip chip--${row.accepted ? "pass" : "fail"}`}>
                            {row.accepted ? "accepted" : "refused"}
                          </span>
                        </td>
                        <td>
                          {row.failed_checks === null || row.failed_checks.length === 0 ? (
                            <span className="kv__note">none</span>
                          ) : (
                            <code>{row.failed_checks.join(", ")}</code>
                          )}
                        </td>
                        <td>{row.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
        </>
      )}
    </div>
  );
}

/**
 * The stage rows, exactly as the writer emitted them.
 *
 * The rows are rendered in the record's own order and with its own field names, including the keys a
 * given stage does not carry. `null_reasons` is shown beside the row, so a null is never mistaken
 * for a zero.
 */
function StageTable({ stages }: { stages: CampaignStage[] | null }) {
  if (stages === null) {
    return <p className="state state--none">The record states no stage rows.</p>;
  }
  const columns = [...new Set(stages.flatMap((stage) => Object.keys(stage)))].filter((key) => key !== "null_reasons");
  return (
    <details className="dsl__more">
      <summary>Stage counts ({stages.length})</summary>
      <p className="dsl__note">
        The writer&rsquo;s own stage rows. A count that does not exist is null with a reason in{" "}
        <code>null_reasons</code>, never 0.
      </p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th scope="col" key={column}>
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {stages.map((stage, index) => (
              // eslint-disable-next-line react/no-array-index-key
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column}>{renderStageCell(stage, column)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {stages.some((stage) => stage.null_reasons !== undefined && Object.keys(stage.null_reasons).length > 0) ? (
        <ul className="list">
          {stages.flatMap((stage, index) =>
            Object.entries(stage.null_reasons ?? {}).map(([field, reason]) => (
              <li key={`${index}-${field}`}>
                stage {stage.name ?? index}: <code>{field}</code> is null — <code>{reason}</code>
              </li>
            )),
          )}
        </ul>
      ) : null}
    </details>
  );
}

function renderStageCell(stage: CampaignStage, column: string) {
  const value = stage[column];
  if (value === undefined || value === null) return <span className="kv__note">—</span>;
  if (typeof value === "object") return <code>{JSON.stringify(value)}</code>;
  return String(value);
}

/**
 * Runtime/cost.
 *
 * The Phase-1 real campaign entry fills this block with measured terms (`specs/p2_design.md` §16.4);
 * a record built by the certified runner — the C6 phases and the fixture campaigns — passes no
 * measurements and so carries `null`. Where it is null this section says the record states no
 * measurement: that is the honest reading of the field, and it is different from a measurement of
 * zero.
 */
function RuntimeCost({ record }: { record: CampaignSummary }) {
  return (
    <div className="runtime">
      <h4 className="job__subhead">Runtime and cost</h4>
      {record.runtime_cost === null ? (
        <p className="state state--none">
          The record states no runtime measurement. <code>runtime_cost</code>{" "}
          {record.runtime_cost_key_present ? (
            <>is present and null — which is what a certified-runner record carries —</>
          ) : (
            <>is absent from the record —</>
          )}{" "}
          so this is a measurement that does not exist, not a measurement of zero. The Gate C record carries the
          extrapolated figure in its own <code>runtime_and_cost</code> block instead.
        </p>
      ) : (
        <Fields>
          {Object.entries(record.runtime_cost).map(([key, value]) => (
            <Field label={key} key={key}>
              <code>{typeof value === "object" ? JSON.stringify(value) : String(value)}</code>
            </Field>
          ))}
        </Fields>
      )}
      {record.stage_names !== null ? (
        <p className="section__note">
          Stages present: {record.stage_names.filter((name) => name !== null).join(", ")}
        </p>
      ) : null}
      {record.hypothesis_families !== null ? (
        <p className="section__note">
          Hypothesis families: <code>{JSON.stringify(record.hypothesis_families)}</code>
        </p>
      ) : null}
    </div>
  );
}
