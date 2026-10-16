/**
 * The P2 discovery chain — the records the Phase-1 real campaigns wrote.
 *
 * The Campaigns panel renders the C6 records (`--records-out`) and the Gate C record; the Trials
 * panel renders the registry. Neither shows the **chain**: the `P1-REAL-…` campaigns
 * `phase1.campaign.run_p2_campaign` runs, whose records are persisted at
 * `data/reports/phase1/<campaign id>/record.json` (`specs/p2_design.md` §13.9). This panel reads
 * exactly those files, and only them.
 *
 * ## Why it sits under **Outcomes**
 *
 * The chain is a record of completed discovery runs: a record is written when a campaign ends, and
 * this panel reads once (`pollMs={0}`). **Now** is the two live-polled panels (Activity, Trials) —
 * "what is happening this second" — and putting a file of finished campaigns there would imply
 * liveness the source does not have. **Outcomes** ("what has it found, and what did it cost") is
 * where the C6 campaign records already live, and the chain is the same kind of thing: what the
 * search ran, stated by the run itself.
 *
 * ## The rendering rules
 *
 *  - **every cell is the record's key** (or the directory listing that named the record), with the
 *    artifact path and its SHA-256 cited beside the campaign that wrote it;
 *  - **a block the record does not carry says so**, with the by-design reason where there is one: a
 *    single-round campaign has no `rounds` block, a campaign that declared no reuse has no `reuse`
 *    block, and the ceiling's three keys are written exactly when a refusal fired;
 *  - **a `null` is never a zero** — `runtime_cost: null` is a measurement that does not exist, and
 *    each null cell of a measured block carries the record's own reason;
 *  - **no statistic is derived across campaigns**. The union of evaluated canonical hashes is the
 *    registry's ([G p.26]); the panel says so and leaves it to the Trials panel, rather than
 *    publishing one the records do not carry. These records hold no performance number at all, and
 *    the panel implies none: the campaigns' gate values, costs and rejection reasons are registry
 *    rows (`trial_results`), which the Trials panel already renders.
 */
import { AbsentBlock, ConsoleHead, Field, Fields, NotStated, SourceLine } from "../components/ConsoleStates";
import { PanelShell, Section } from "../components/Panel";
import type { ChainCampaign, P2ChainPayload } from "../console/types";
import { useConsole } from "../console/useConsole";
import { formatInteger } from "../format/numbers";

export function P2ChainPanel() {
  const chain = useConsole<P2ChainPayload>("/p2chain");
  const payload = chain.data;

  return (
    <PanelShell
      title="The discovery chain — what the real campaigns ran"
      contract="The P1-REAL campaign records phase1.campaign writes at data/reports/phase1/<campaign id>/record.json, read-only. Every cell is the record's own key or the directory listing that named it; the console derives nothing across campaigns, and the union of evaluated hashes belongs to the Trials panel (the registry)."
    >
      <ConsoleHead
        endpoint="/console/p2chain"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={chain.loading}
        error={chain.error}
        pollMs={0}
        onRefresh={chain.refresh}
      />

      {chain.endpointMissing ? (
        <p className="state state--error">
          <strong>The console service does not answer this endpoint.</strong> The service may predate this panel, or{" "}
          <code>VITE_CONSOLE_BASE</code> may point at something else.
        </p>
      ) : null}

      {payload !== null && payload.available === false ? (
        <Section title="The chain">
          <AbsentBlock
            headline="No Phase-1 campaign chain at this path"
            lines={[
              `Looked at ${payload.path} for directories named ${payload.prefix}* (each holding ${payload.record_filename}).`,
              payload.error ?? "",
              "The chain root is where the Phase-1 entry writes each campaign's record beside its world: `data/reports/phase1/<campaign id>/record.json` (specs/p2_design.md §13.9). `--chain-root` points the service at another checkout.",
              "No campaign is shown because the chain root does not exist — this is not a chain with zero campaigns.",
            ]}
          />
        </Section>
      ) : null}

      {payload?.available ? (
        <>
          <Section title={`The chain (${formatInteger(payload.summary.campaigns_listed)} campaign${payload.summary.campaigns_listed === 1 ? "" : "s"})`}>
            <p className="section__note">
              Root <code>{payload.root.path}</code>, scanned for <code>{payload.root.prefix}*</code> directories in campaign-id
              order. A campaign directory exists as soon as the entry starts; the record appears when the campaign ends.
            </p>

            <div className="tallies">
              <span className="tally">
                <span className="tally__value">{formatInteger(payload.summary.campaigns_listed)}</span>
                <span className="tally__label">campaigns listed</span>
              </span>
              <span className="tally">
                <span className="tally__value">{formatInteger(payload.summary.records_parsed)}</span>
                <span className="tally__label">records read</span>
              </span>
              <span className="tally">
                <span className="tally__value">{formatInteger(payload.summary.records_absent)}</span>
                <span className="tally__label">records not written yet</span>
              </span>
              {payload.summary.records_unparseable > 0 ? (
                <span className="tally">
                  <span className="tally__value">
                    <span className="chip chip--fail">{formatInteger(payload.summary.records_unparseable)}</span>
                  </span>
                  <span className="tally__label">records not parseable</span>
                </span>
              ) : null}
              {payload.summary.records_not_readable > 0 ? (
                <span className="tally">
                  <span className="tally__value">
                    <span className="chip chip--fail">{formatInteger(payload.summary.records_not_readable)}</span>
                  </span>
                  <span className="tally__label">records not readable</span>
                </span>
              ) : null}
            </div>

            {payload.invalid.length > 0 ? (
              <ul className="list">
                {payload.invalid.map((entry) => (
                  <li key={entry}>
                    <span className="chip chip--fail">not a campaign</span> {entry}
                  </li>
                ))}
              </ul>
            ) : null}

            <p className="section__note">
              <strong>The union of evaluated canonical hashes is not computed here.</strong>{" "}
              {payload.summary.evaluated_canonical_hashes.note} The authority is{" "}
              <code>{payload.summary.evaluated_canonical_hashes.authority}</code>.
            </p>
          </Section>

          <Section title="Exits, counted by stage">
            <p className="section__note">
              Each campaign&rsquo;s own <code>pipeline_exits</code> rows, grouped by the stage prefix of their key. The rows
              are the record&rsquo;s; the grouping adds nothing the record does not state, and no total is published.
            </p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">campaign</th>
                    <th scope="col">record</th>
                    <th scope="col">exits by stage</th>
                  </tr>
                </thead>
                <tbody>
                  {payload.summary.by_campaign.map((row) => (
                    <tr key={row.campaign_id}>
                      <td>
                        <code>{row.campaign_id}</code>
                      </td>
                      <td>
                        <RecordStateChip state={row.record_state} />
                      </td>
                      <td>
                        {row.exits_by_stage === null ? (
                          <span className="kv__note">the record states no exits</span>
                        ) : Object.keys(row.exits_by_stage).length === 0 ? (
                          <span className="kv__note">an empty map: no proposal left the pipeline</span>
                        ) : (
                          <code>
                            {Object.entries(row.exits_by_stage)
                              .map(([stage, count]) => `${stage} ${count}`)
                              .join(" · ")}
                          </code>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>

          {payload.campaigns.map((campaign) => (
            <ChainCard key={campaign.campaign_id} campaign={campaign} />
          ))}
        </>
      ) : null}
    </PanelShell>
  );
}

/**
 * One campaign of the chain.
 *
 * A campaign whose record is not there is rendered as exactly that — with the path the entry will
 * write and the reason the record does not exist yet — never as a row of zeros. The three
 * not-readable states each keep their own wording: a file that is not JSON, a file the reader
 * refused, and a path that is not a file are three different facts.
 */
function ChainCard({ campaign }: { campaign: ChainCampaign }) {
  const source =
    campaign.record_sha256 !== null && campaign.record_bytes !== null && campaign.record_mtime_utc !== null
      ? {
          path: campaign.record_path,
          sha256: campaign.record_sha256,
          bytes: campaign.record_bytes,
          mtime_utc: campaign.record_mtime_utc,
        }
      : null;

  return (
    <section className="campaign">
      <header className="campaign__head">
        <div>
          <code className="candidate__id">{campaign.campaign_id}</code>
          <span className="candidate__family">
            {campaign.design === null ? <NotStated what="a design" /> : <strong>{campaign.design}</strong>}
            {campaign.design_role === null ? null : <span className="kv__note"> · {campaign.design_role}</span>}
          </span>
        </div>
        <div className="candidate__state">
          <RecordStateChip state={campaign.record_state} />
        </div>
      </header>

      {source === null ? (
        <div className="console-source">
          <code className="console-source__path" title={campaign.record_path}>
            {campaign.record_path}
          </code>
          <span className="chip chip--none">no record read</span>
        </div>
      ) : (
        <SourceLine label="this campaign's record" source={source} />
      )}

      {campaign.record_state !== "present" ? <RecordAbsence campaign={campaign} /> : null}

      {campaign.campaign_id_matches_directory === false ? (
        <p className="state state--error">
          <strong>This record names a different campaign.</strong> Its directory is{" "}
          <code>{campaign.campaign_id}</code> and the record states <code>{campaign.stated_campaign_id}</code>. The two
          sources are shown as they disagree rather than resolved in either direction.
        </p>
      ) : null}

      {campaign.record_state === "present" ? (
        <>
          <Fields>
            <Field label="Code commit">
              {campaign.code_commit === null ? <NotStated what="a code commit" /> : <code>{campaign.code_commit}</code>}
            </Field>
            <Field label="Scale">
              {campaign.scale === null ? <NotStated what="a scale" /> : <code>{campaign.scale}</code>}
            </Field>
            <Field label="Spec">
              {campaign.spec.path === null ? (
                <NotStated what="a spec identity" />
              ) : (
                <code>
                  {campaign.spec.path}
                  {campaign.spec.sha256 === null ? "" : ` · ${campaign.spec.sha256.slice(0, 12)}…`}
                  {campaign.spec.status_required === null ? "" : ` · requires ${campaign.spec.status_required}`}
                </code>
              )}
            </Field>
            <Field label="World">
              {campaign.world.world_id === null ? <NotStated what="a world id" /> : <code>{campaign.world.world_id}</code>}
            </Field>
            <Field label="World root">
              {campaign.world.world_root === null ? <NotStated what="a world root" /> : <code>{campaign.world.world_root}</code>}
            </Field>
            <Field label="World digest">
              {campaign.world.tables_hash_matches_world_hash === null ? (
                <NotStated what="a world digest" />
              ) : (
                <code>
                  {(campaign.world.generator_tables_hash ?? campaign.world.tables_world_hash ?? "").slice(0, 16)}…
                </code>
              )}
            </Field>
            <Field label="World kind">
              {campaign.world.world_kind === null ? <NotStated what="a world kind" /> : <code>{campaign.world.world_kind}</code>}
            </Field>
            <Field label="Promotion">
              {campaign.promotion === null ? (
                <NotStated what="a promotion block" />
              ) : (
                <>
                  <span className={`chip chip--${(campaign.promotion.R_b ?? 0) > 0 ? "warn" : "none"}`}>
                    R_b = {campaign.promotion.R_b ?? "not stated"}
                  </span>{" "}
                  <span className="chip chip--none">I_b = {campaign.promotion.I_b ?? "not stated"}</span>
                  {campaign.promotion.final_decision_reason !== null ? (
                    <span className="kv__note"> final_decision: {campaign.promotion.final_decision_reason}</span>
                  ) : null}
                </>
              )}
            </Field>
            <Field label="Evaluations">
              {campaign.evaluations === null ? (
                <NotStated what="an evaluation stage row" />
              ) : (
                <>
                  <span className="chip chip--none">attempted {formatInteger(campaign.evaluations.attempted)}</span>{" "}
                  <span className="chip chip--pass">completed {formatInteger(campaign.evaluations.completed)}</span>{" "}
                  <span className={`chip chip--${(campaign.evaluations.failed ?? 0) > 0 ? "fail" : "none"}`}>
                    failed {formatInteger(campaign.evaluations.failed)}
                  </span>
                  {campaign.evaluations.failure_reason !== null ? (
                    <span className="kv__note"> · {campaign.evaluations.failure_reason}</span>
                  ) : campaign.evaluations.failure_reason_reason !== null ? (
                    <span className="kv__note"> · {campaign.evaluations.failure_reason_reason}</span>
                  ) : null}
                </>
              )}
            </Field>
            <Field label="Budget">
              {campaign.budget === null ? (
                <NotStated what="a budget block" />
              ) : (
                <code>
                  {Object.entries(campaign.budget.block)
                    .map(([key, value]) => `${key} = ${String(value)}`)
                    .join(" · ")}
                </code>
              )}
            </Field>
            <Field label="Workers">
              {campaign.workers === null ? (
                <NotStated what="a workers block" />
              ) : (
                <code>{JSON.stringify(campaign.workers)}</code>
              )}
            </Field>
            <Field label="Panel cache">
              {campaign.cache === null ? <NotStated what="a cache block" /> : <code>{JSON.stringify(campaign.cache)}</code>}
            </Field>
          </Fields>

          <CeilingNote campaign={campaign} />
          <RoundsSection campaign={campaign} />
          <ExitsTable campaign={campaign} />
          <FailureRows campaign={campaign} />
          <CriticSection campaign={campaign} />
          <ReuseSection campaign={campaign} />
          <RuntimeCost campaign={campaign} />
        </>
      ) : null}
    </section>
  );
}

/** The record's state, and only `absent` is "not produced yet". */
function RecordStateChip({ state }: { state: ChainCampaign["record_state"] }) {
  if (state === "present") return <span className="chip chip--pass">record read</span>;
  if (state === "absent") return <span className="chip chip--none">record not written yet</span>;
  if (state === "unparseable") return <span className="chip chip--fail">record not parseable</span>;
  return <span className="chip chip--fail">record not readable</span>;
}

/** Why a campaign's record is not on screen — said for the state it is in, never collapsed. */
function RecordAbsence({ campaign }: { campaign: ChainCampaign }) {
  const path = campaign.record_path;
  if (campaign.record_state === "absent") {
    return (
      <AbsentBlock
        headline="Not produced yet"
        lines={[
          `${path} does not exist.`,
          "The Phase-1 entry writes this record when the campaign ends (specs/p2_design.md §13.9), beside the campaign's world/. A campaign that is still running has a directory and no record yet.",
          "No block is shown as a zero: the record states nothing, because there is no record.",
        ]}
      />
    );
  }
  if (campaign.record_state === "unparseable") {
    return (
      <p className="state state--error">
        <strong>This record is not JSON.</strong> {campaign.record_error} The file is there — its digest is above — and
        nothing in it is rendered, because a file that does not parse states nothing.
      </p>
    );
  }
  return (
    <p className="state state--error">
      <strong>This record could not be read.</strong> {campaign.record_error} This is not &ldquo;not produced yet&rdquo;: the
      path exists and the reader refused it, and the two are different facts.
    </p>
  );
}

/** The declared-hypothesis ceiling's own accounting, when a refusal fired (§16.1). */
function CeilingNote({ campaign }: { campaign: ChainCampaign }) {
  const ceiling = campaign.budget?.ceiling;
  if (ceiling === undefined || ceiling === null) return null;
  return (
    <p className="section__note">
      {ceiling.stated ? (
        <>
          <span className="chip chip--warn">hypothesis ceiling reached</span> The record states the ceiling&rsquo;s own
          accounting: drawn <code>{ceiling.drawn ?? "not stated"}</code>, admitted{" "}
          <code>{ceiling.admitted ?? "not stated"}</code>, refused by the ceiling{" "}
          <code>{ceiling.refused_by_ceiling ?? "not stated"}</code> — reconciling exactly (drawn = admitted + refused). The
          refused tail carries no attempt row and no registry state: it never became the campaign&rsquo;s attempt, and its
          evidence is the round row, the budget keys and the exits.
        </>
      ) : (
        <>
          The record states no ceiling-refusal keys: <code>hypothesis_proposals_drawn</code> /{" "}
          <code>_admitted</code> / <code>_refused_by_ceiling</code> are written <strong>exactly when a refusal fired</strong>{" "}
          (§16.1), so this campaign is one that stayed under its declared ceiling.
        </>
      )}
    </p>
  );
}

/** The `rounds` block: written exactly when the campaign declared more than one round. */
function RoundsSection({ campaign }: { campaign: ChainCampaign }) {
  const rounds = campaign.rounds;
  return (
    <div className="runtime">
      <h4 className="job__subhead">Rounds</h4>
      {rounds === null ? (
        <p className="state state--none">
          The record states no rounds block. A campaign that declares a single round has none <em>by design</em> — the
          block is the loop&rsquo;s own evidence, and it exists exactly when the loop is a loop (§14, §16.3) — so the
          console does not read this as &ldquo;one round&rdquo;.
        </p>
      ) : (
        <>
          <Fields>
            <Field label="Rounds run">
              {rounds.count === null ? <NotStated what="a round count" /> : formatInteger(rounds.count)}
            </Field>
            <Field label="Stop">
              {rounds.stop_reason === null ? <NotStated what="a stop reason" /> : <code>{rounds.stop_reason}</code>}
            </Field>
            <Field label="Drawn / admitted / refused by the ceiling">
              <code>
                {rounds.drawn ?? "not stated"} / {rounds.admitted ?? "not stated"} /{" "}
                {rounds.refused_by_ceiling ?? "not stated"}
              </code>
            </Field>
          </Fields>
          {rounds.per_round === null ? (
            <p className="state state--none">The record states no per-round rows.</p>
          ) : (
            <details className="dsl__more">
              <summary>Per-round rows ({rounds.per_round.length})</summary>
              <p className="dsl__note">
                The record&rsquo;s own rows. Each reconciles: <code>proposed == drawn</code>,{" "}
                <code>drawn == admitted + refused_by_ceiling</code>, <code>reviewed == admitted</code> (§16.3).
              </p>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">round</th>
                      <th scope="col">proposed</th>
                      <th scope="col">drawn</th>
                      <th scope="col">admitted</th>
                      <th scope="col">refused by ceiling</th>
                      <th scope="col">reviewed</th>
                      <th scope="col">accepted</th>
                      <th scope="col">refused</th>
                      <th scope="col">evaluated</th>
                      <th scope="col">failed</th>
                      <th scope="col">screened</th>
                      <th scope="col">kept</th>
                      <th scope="col">repeated specs</th>
                      <th scope="col">stopped families</th>
                      <th scope="col">refusals by check</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rounds.per_round.map((row, index) => (
                      // eslint-disable-next-line react/no-array-index-key
                      <tr key={row.index ?? index}>
                        <td>{row.index === null ? "—" : formatInteger(row.index)}</td>
                        <td>{formatInteger(row.proposed)}</td>
                        <td>{formatInteger(row.drawn)}</td>
                        <td>{formatInteger(row.admitted)}</td>
                        <td>{formatInteger(row.refused_by_ceiling)}</td>
                        <td>{formatInteger(row.reviewed)}</td>
                        <td>{formatInteger(row.accepted)}</td>
                        <td>{formatInteger(row.refused)}</td>
                        <td>{formatInteger(row.evaluated)}</td>
                        <td>{formatInteger(row.failed)}</td>
                        <td>{formatInteger(row.screened)}</td>
                        <td>{formatInteger(row.kept)}</td>
                        <td>{formatInteger(row.repeated_specifications)}</td>
                        <td>{formatInteger(row.stopped_families)}</td>
                        <td>
                          {row.rejected_per_check === null ? (
                            <span className="kv__note">—</span>
                          ) : (
                            <code>
                              {Object.entries(row.rejected_per_check)
                                .map(([check, count]) => `${check} ${count}`)
                                .join(" · ")}
                            </code>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </div>
  );
}

/** The `pipeline_exits` map, as the record wrote it: every proposal classified once, by stage:code. */
function ExitsTable({ campaign }: { campaign: ChainCampaign }) {
  return (
    <div className="runtime">
      <h4 className="job__subhead">Pipeline exits</h4>
      {campaign.exits === null ? (
        <p className="state state--none">
          The record states no <code>pipeline_exits</code> map. That map is written by the Phase-1 entry itself
          (specs/p2_design.md §13.9), so its absence here means the record predates it — not that no proposal left the
          pipeline.
        </p>
      ) : campaign.exits.rows.length === 0 ? (
        <p className="state state--none">
          The record states an <strong>empty</strong> exits map: the pipeline received no proposal at all, which the critic
          block below explains.
        </p>
      ) : (
        <>
          <p className="dsl__note">
            Why every proposal left the pipeline, one classification per proposal, from the pipeline&rsquo;s own outcomes.
            The counts are the record&rsquo;s; the stage grouping is the same rows read by their own key prefix.
          </p>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">stage</th>
                  <th scope="col">code</th>
                  <th scope="col">count</th>
                  <th scope="col">key</th>
                </tr>
              </thead>
              <tbody>
                {campaign.exits.rows.map((row) => (
                  <tr key={row.key}>
                    <td>
                      <code>{row.stage}</code>
                    </td>
                    <td>{row.code === null ? <span className="kv__note">no code stated</span> : <code>{row.code}</code>}</td>
                    <td>{formatInteger(row.count)}</td>
                    <td>
                      <code>{row.key}</code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

/** The evidence behind each failed evaluation — the record's own rows. */
function FailureRows({ campaign }: { campaign: ChainCampaign }) {
  const rows = campaign.evaluation_failures;
  return (
    <div className="runtime">
      <h4 className="job__subhead">Failed evaluations</h4>
      {rows === null ? (
        <p className="state state--none">
          The record states no <code>evaluation_failures</code> rows. The exits map above still names the class of every
          failure; these rows carry its evidence (the instrument and the day), and a record written before they were added
          states none.
        </p>
      ) : rows.length === 0 ? (
        <p className="state state--none">The record states that no evaluation failed. Its own list is empty, not absent.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">attempt</th>
                <th scope="col">family</th>
                <th scope="col">canonical hash</th>
                <th scope="col">code</th>
                <th scope="col">detail</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.attempt_id}-${row.code}`}>
                  <td>{row.attempt_id === null ? <span className="kv__note">—</span> : <code>{row.attempt_id}</code>}</td>
                  <td>{row.family ?? <span className="kv__note">—</span>}</td>
                  <td>
                    {row.canonical_hash === null ? (
                      <span className="kv__note">—</span>
                    ) : (
                      <code title={row.canonical_hash}>{row.canonical_hash.slice(0, 18)}…</code>
                    )}
                  </td>
                  <td>{row.code === null ? <span className="kv__note">—</span> : <code>{row.code}</code>}</td>
                  <td>{row.detail ?? <span className="kv__note">no detail stated</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** The `critic` block (C6-R15): the propose-stage filter's own record. */
function CriticSection({ campaign }: { campaign: ChainCampaign }) {
  const critic = campaign.critic;
  return (
    <div className="critic">
      <h4 className="job__subhead">
        The critic block{" "}
        {campaign.critic_version === null ? null : <span className="kv__note">· {campaign.critic_version}</span>}
      </h4>
      {critic === null ? (
        <p className="state state--none">
          The record states no critic block. That block is the propose-stage filter&rsquo;s evidence (C6-R15); a record
          written before the filter was wired carries no such key, and the console shows that rather than a zero.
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
            The record states the block&rsquo;s own role: <code>{critic.role ?? "not stated"}</code>, and{" "}
            <code>overrides_promotion</code> ={" "}
            {critic.overrides_promotion === null ? "not stated" : String(critic.overrides_promotion)}. The critic is a
            propose-stage <strong>filter</strong>: a refused proposal is dropped before the pipeline sees it and never
            evaluated, and its verdicts cannot promote (PD54).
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
          {critic.board === null ? (
            <p className="state state--none">The record states no critic board.</p>
          ) : critic.board.length === 0 ? (
            <p className="state state--none">The record states an empty board: nothing was reviewed.</p>
          ) : (
            <details className="dsl__more">
              <summary>
                The board ({formatInteger(critic.board.length)} reviewed proposal{critic.board.length === 1 ? "" : "s"})
              </summary>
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
                    {critic.board.map((row, index) => (
                      <tr key={`${row.attempt_id}-${row.variant}-${index}`}>
                        <td>{row.attempt_id === null ? <span className="kv__note">—</span> : <code>{row.attempt_id}</code>}</td>
                        <td>{row.family ?? <span className="kv__note">—</span>}</td>
                        <td>{row.variant ?? <span className="kv__note">—</span>}</td>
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
                        <td>{row.detail ?? <span className="kv__note">no detail stated</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </div>
  );
}

/** The `reuse` block (§15), including the resolver's own miss breakdown (§16.5). */
function ReuseSection({ campaign }: { campaign: ChainCampaign }) {
  const reuse = campaign.reuse;
  return (
    <div className="runtime">
      <h4 className="job__subhead">Evaluation reuse</h4>
      {reuse === null ? (
        <p className="state state--none">
          The record states no reuse block. It is written <em>exactly</em> when the campaign was run with
          prior-evaluation reuse declared (§15), so its absence means this campaign declared none — not that it reused
          nothing.
        </p>
      ) : (
        <>
          <Fields>
            <Field label="Declared / reused">
              <>
                <span className="chip chip--none">declared {String(reuse.declared)}</span>{" "}
                <span className={`chip chip--${(reuse.evaluations_reused ?? 0) > 0 ? "pass" : "none"}`}>
                  evaluations reused {reuse.evaluations_reused ?? "not stated"}
                </span>
              </>
            </Field>
            <Field label="Reason">
              {reuse.reason === null ? (
                <span className="kv__note">none stated — the record reused at least one evaluation</span>
              ) : (
                <code>{reuse.reason}</code>
              )}
            </Field>
          </Fields>
          {reuse.misses === null ? (
            <p className="section__note">
              The record states no <code>misses</code> breakdown. The resolver writes it after the run (§16.5), so a record
              written before it existed states none — and zero reuse then carries only the single reason above.
            </p>
          ) : (
            <p className="section__note">
              The resolver&rsquo;s own counts: {Object.entries(reuse.misses).map(([key, count]) => `${key} = ${count}`).join(" · ")}{" "}
              — the three miss reasons are what a bare zero could not tell apart.
            </p>
          )}
          {reuse.reused === null ? (
            <p className="state state--none">The record states no reused rows.</p>
          ) : reuse.reused.length === 0 ? (
            <p className="state state--none">The record states that no evaluation was reused: its own list is empty.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">attempt</th>
                    <th scope="col">canonical hash</th>
                    <th scope="col">prior trial</th>
                    <th scope="col">prior attempt</th>
                    <th scope="col">prior campaign</th>
                  </tr>
                </thead>
                <tbody>
                  {reuse.reused.map((row, index) => (
                    <tr key={`${row.attempt_id}-${row.prior_attempt_id}-${index}`}>
                      <td>{row.attempt_id === null ? <span className="kv__note">—</span> : <code>{row.attempt_id}</code>}</td>
                      <td>
                        {row.canonical_hash === null ? (
                          <span className="kv__note">—</span>
                        ) : (
                          <code title={row.canonical_hash}>{row.canonical_hash.slice(0, 18)}…</code>
                        )}
                      </td>
                      <td>{row.trial_id === null ? <span className="kv__note">—</span> : <code>{row.trial_id}</code>}</td>
                      <td>
                        {row.prior_attempt_id === null ? <span className="kv__note">—</span> : <code>{row.prior_attempt_id}</code>}
                      </td>
                      <td>
                        {row.prior_campaign_id === null ? (
                          <span className="kv__note">—</span>
                        ) : (
                          <code>{row.prior_campaign_id}</code>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/**
 * Runtime/cost ([G p.25]), rendered key by key exactly as the record states it.
 *
 * A null cell is a term the record does not measure, and the record's own `<key>_reason` is printed
 * beside it — never a zero. When the whole block is null the panel names the field and says which
 * paths write it.
 */
function RuntimeCost({ campaign }: { campaign: ChainCampaign }) {
  const block = campaign.runtime_cost;
  const reasonSuffix = "_reason";
  return (
    <div className="runtime">
      <h4 className="job__subhead">Runtime and cost</h4>
      {block === null ? (
        <p className="state state--none">
          The record states no runtime measurement. <code>runtime_cost</code>{" "}
          {campaign.keys?.runtime_cost === true ? (
            <>is present and null — which is what a certified-runner record carries —</>
          ) : (
            <>is absent from the record —</>
          )}{" "}
          so this is a measurement that does not exist, not a measurement of zero. The Phase-1 real campaign entry fills
          the block with measured terms (specs/p2_design.md §16.4); the certified C6 paths pass no measurements.
        </p>
      ) : (
        <Fields>
          {Object.entries(block)
            .filter(([key]) => !key.endsWith(reasonSuffix))
            .map(([key, value]) => {
              const reason = block[`${key}${reasonSuffix}`];
              return (
                <Field label={key} key={key}>
                  {value === null ? (
                    <NotStated what={key} reason={typeof reason === "string" ? reason : null} />
                  ) : (
                    <code>{typeof value === "object" ? JSON.stringify(value) : String(value)}</code>
                  )}
                </Field>
              );
            })}
          {/* A reason whose own subject key the block does not carry would otherwise be invisible. */}
          {Object.entries(block)
            .filter(([key]) => key.endsWith(reasonSuffix) && !(key.slice(0, -reasonSuffix.length) in block))
            .map(([key, value]) => (
              <Field label={key} key={key}>
                <code>{String(value)}</code>
              </Field>
            ))}
        </Fields>
      )}
      <p className="section__note">
        These records carry no performance statistic, and the console implies none: <code>R_b</code> and <code>I_b</code>{" "}
        are promotion counts, and the campaigns&rsquo; gate values, costs and rejection reasons are registry rows
        (<code>trial_results</code>), which the Trials panel renders. Every number on this card is the record&rsquo;s own,
        cited with the record&rsquo;s path and digest above.
      </p>
    </div>
  );
}
