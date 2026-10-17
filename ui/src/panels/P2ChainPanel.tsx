/**
 * The P2 discovery chain - a campaign browser over the Phase-1 real campaigns.
 *
 * The Campaigns panel renders the C6 records (`--records-out`) and the Gate C record; the Trials
 * panel renders the registry. Neither shows the **chain**: the `P1-REAL-...` campaigns
 * `phase1.campaign.run_p2_campaign` runs, whose records are persisted at
 * `data/reports/phase1/<campaign id>/record.json` (`specs/p2_design.md` sec.13.9). This panel reads
 * those files through `/console/p2chain` and the campaign's registry rows through
 * `/console/trials?campaign=<id>`.
 *
 * ## What the browser shows, minimized
 *
 *  - a **campaign list** with the service's status: recorded, running, record absent (a directory
 *    that ended without a record and is no longer demonstrably active), or the record's own
 *    unreadable state. A recorded campaign also shows its own proposals, unique evaluations and
 *    model cost;
 *  - the **selected campaign's default detail**: a status line with the record's stop reason, four
 *    numbers (unique evaluations, proposals, campaign seconds, model cost), the live `run.log` tail
 *    only while the service says the campaign is running, and the hypotheses as compact rows
 *    (family | variant | one-line score/source preview). A row expands to the [G p.28] seven-field
 *    card, the declared parameters, the canonical DSL rendered through `DslSource`, and the
 *    original proposal verbatim;
 *  - everything technical - identity and digests, budget, rounds, exits, failed evaluations, reuse,
 *    runtime/cost, the critic block, promotion, the attempts table and the record-absence
 *    explanation - behind ONE collapsed "Technical detail" disclosure;
 *  - an **honest empty state** for campaigns that ran before proposal recording landed: the
 *    proposal text is not reconstructed from families, logs or any other source.
 *
 * ## The rendering rules
 *
 *  - **every cell is the record's key** (or the directory listing that named the record), with the
 *    artifact path and its SHA-256 cited beside the campaign that wrote it;
 *  - **a block the record does not carry says so**, with the by-design reason where there is one: a
 *    single-round campaign has no `rounds` block, a campaign that declared no reuse has no `reuse`
 *    block, and the ceiling's three keys are written exactly when a refusal fired;
 *  - **a `null` is never a zero** - `runtime_cost: null` is a measurement that does not exist, and
 *    each null cell of a measured block carries the record's own reason;
 *  - **no statistic is derived across campaigns**. The union of evaluated canonical hashes is the
 *    registry's ([G p.26]); the panel says so and leaves it to the Trials panel, rather than
 *    publishing one the records do not carry.
 *
 * ## Polling
 *
 * `/console/p2chain` is re-read every 5 s: an in-progress campaign has a live log and a record
 * that appears when it ends. The campaign's registry rows are re-read every 5 s only while the
 * campaign is in progress; a recorded campaign's proposals are read once per selection.
 */
import { useEffect, useState } from "react";
import {
  AbsentBlock,
  CampaignStatusChip,
  ConsoleHead,
  Field,
  Fields,
  NotStated,
  SourceLine,
  StateChip,
  type CampaignDisplayStatus,
} from "../components/ConsoleStates";
import { Disclosure } from "../components/Disclosure";
import { PanelShell, Section, StatTile } from "../components/Panel";
import { LIVE_POLL_MS } from "../console/config";
import type {
  Candidate,
  ChainCampaign,
  ChainLogTail,
  P2ChainPayload,
  TrialsPayload,
} from "../console/types";
import { useConsole, type ConsoleResult } from "../console/useConsole";
import { DslSource } from "../dsl/DslSource";
import { abbreviateDigest, formatInteger } from "../format/numbers";

/** A stable empty list, so the selection effect's dependency does not change on every render. */
const NO_CAMPAIGNS: ChainCampaign[] = [];

/** The typographic dash the recording sentence uses, built without a non-ASCII source byte. */
const EM_DASH = String.fromCharCode(0x2014);

export function P2ChainPanel() {
  const chain = useConsole<P2ChainPayload>("/p2chain", { pollMs: LIVE_POLL_MS });
  const payload = chain.data;
  const campaigns = payload?.available === true ? payload.campaigns : NO_CAMPAIGNS;
  const [selectedId, setSelectedId] = useState<string | null>(null);

  // Keep a selection across polls, and move it when the selected campaign leaves the chain. The
  // first campaign in chain order is the default: the service's order, never a re-sort here.
  useEffect(() => {
    if (campaigns.length === 0) {
      if (selectedId !== null) setSelectedId(null);
      return;
    }
    const stillListed = campaigns.some((campaign) => campaign.campaign_id === selectedId);
    if (!stillListed) setSelectedId(campaigns[0]?.campaign_id ?? null);
  }, [campaigns, selectedId]);

  const selected = campaigns.find((campaign) => campaign.campaign_id === selectedId) ?? null;

  return (
    <PanelShell
      title="Campaign browser - the discovery chain"
      contract="Reads /console/p2chain every 5 s and, for the selected campaign, /console/trials?campaign=<id> (every 5 s while it is in progress, once per selection when recorded). Every record cell is the record's own key; a proposal is shown only when the registry states it, and a campaign that ran before recording landed says exactly that."
    >
      <ConsoleHead
        endpoint="/console/p2chain"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={chain.loading}
        error={chain.error}
        pollMs={LIVE_POLL_MS}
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
              "The chain root is where the Phase-1 entry writes each campaign's record beside its world: `data/reports/phase1/<campaign id>/record.json` (specs/p2_design.md sec.13.9). `--chain-root` points the service at another checkout.",
              "No campaign is shown because the chain root does not exist - this is not a chain with zero campaigns.",
            ]}
          />
        </Section>
      ) : null}

      {payload?.available ? (
        <>
          <div className="chain-line">
            <strong>
              {formatInteger(payload.summary.campaigns_listed)} campaign
              {payload.summary.campaigns_listed === 1 ? "" : "s"}
            </strong>
            <span>{formatInteger(payload.summary.records_parsed)} recorded</span>
            <span>{formatInteger(payload.summary.records_absent)} without a record</span>
            {payload.summary.records_unparseable > 0 ? (
              <span className="chip chip--fail">{formatInteger(payload.summary.records_unparseable)} not parseable</span>
            ) : null}
            {payload.summary.records_not_readable > 0 ? (
              <span className="chip chip--fail">{formatInteger(payload.summary.records_not_readable)} not readable</span>
            ) : null}
            <Disclosure summary="Chain summary" className="chain-summary">
              <p className="section__note">
                Root <code>{payload.root.path}</code>, scanned for <code>{payload.root.prefix}*</code> directories in
                campaign-id order. A campaign directory exists as soon as the entry starts; the record appears when the
                campaign ends.
              </p>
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
            </Disclosure>
          </div>

          <div className="browser">
            <nav className="browser__list" aria-label="Campaigns">
              <h3 className="browser__heading">Campaigns</h3>
              {campaigns.length === 0 ? (
                <p className="state state--none">The chain root holds no campaign directory.</p>
              ) : (
                <ul className="browser__items">
                  {campaigns.map((campaign) => {
                    const status = displayStatus(campaign);
                    const active = campaign.campaign_id === selectedId;
                    return (
                      <li key={campaign.campaign_id}>
                        <button
                          type="button"
                          className={`browser__item${active ? " browser__item--active" : ""}`}
                          aria-pressed={active}
                          onClick={() => setSelectedId(campaign.campaign_id)}
                        >
                          <span className="browser__item-head">
                            <code className="browser__id">{campaign.campaign_id}</code>
                            <CampaignStatusChip status={status} title={campaign.status_reason ?? null} />
                          </span>
                          {status === "recorded" ? <RecordedSummary campaign={campaign} /> : null}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </nav>

            <div className="browser__detail">
              {selected === null ? (
                <p className="state state--none">Select a campaign to see its record and proposals.</p>
              ) : (
                // Keyed by campaign id: a new selection must not show the previous campaign's
                // registry rows while its own read is in flight.
                <CampaignDetail key={selected.campaign_id} campaign={selected} />
              )}
            </div>
          </div>
        </>
      ) : null}
    </PanelShell>
  );
}

/** The service's status, or the conservative reading of a service that does not state one. */
function displayStatus(campaign: ChainCampaign): CampaignDisplayStatus {
  if (campaign.status !== undefined && campaign.status !== null) return campaign.status;
  return campaign.record_state === "present" ? "recorded" : "not_written";
}

/** The record's own budget figures, shown in the campaign list; nothing is derived. */
function RecordedSummary({ campaign }: { campaign: ChainCampaign }) {
  const proposals = numberOrNull(campaign.budget?.block.hypothesis_proposals);
  const evaluations = numberOrNull(campaign.budget?.block.unique_evaluations_used);
  const rawCost = campaign.runtime_cost?.model_cost_per_campaign ?? campaign.runtime_cost?.model_cost;
  const cost = rawCost === undefined || rawCost === null || rawCost === "" ? null : rawCost;
  return (
    <span className="browser__summary">
      <span>{proposals === null ? "proposals not stated" : `${formatInteger(proposals)} proposals`}</span>
      <span>{evaluations === null ? "unique evals not stated" : `${formatInteger(evaluations)} unique evals`}</span>
      <span>{cost === null ? "cost not stated" : `${renderScalar(cost)} USD`}</span>
    </span>
  );
}

/** A number the record states, accepting the JSON forms a record may carry. */
function numberOrNull(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

/**
 * One campaign's detail, minimized.
 *
 * The default view is the status line, four numbers and the compact hypothesis rows. Everything
 * technical - identity and digests, budget, rounds, exits, failures, reuse, runtime/cost, critic,
 * promotion, the attempts table and the record-absence explanation - is behind one "Technical
 * detail" disclosure. The live log is visible only while the service says the campaign is running;
 * otherwise a captured log sits inside the technical detail.
 */
function CampaignDetail({ campaign }: { campaign: ChainCampaign }) {
  const inProgress = campaign.status === "in_progress";
  const endpoint = `/trials?campaign=${encodeURIComponent(campaign.campaign_id)}`;
  // Two reads of the same endpoint, only one enabled at a time: a recorded campaign is read once
  // per selection; an in-progress campaign is re-read on the live poll. useConsole's `enabled`
  // keeps the inactive read from touching the service.
  const once = useConsole<TrialsPayload>(endpoint, { pollMs: 0, enabled: !inProgress });
  const live = useConsole<TrialsPayload>(endpoint, { pollMs: LIVE_POLL_MS, enabled: inProgress });
  const trials = inProgress ? live : once;

  const allCandidates = trials.data?.candidates ?? [];
  const candidates = allCandidates.filter((candidate) => candidate.campaign_id === campaign.campaign_id);
  const foreign = allCandidates.length - candidates.length;

  const source =
    campaign.record_sha256 !== null && campaign.record_bytes !== null && campaign.record_mtime_utc !== null
      ? {
          path: campaign.record_path,
          sha256: campaign.record_sha256,
          bytes: campaign.record_bytes,
          mtime_utc: campaign.record_mtime_utc,
        }
      : null;

  const stopReason = campaign.rounds?.stop_reason ?? null;
  const uniqueEvaluations = recordNumber(campaign, campaign.budget?.block.unique_evaluations_used);
  const proposals = recordNumber(campaign, campaign.budget?.block.hypothesis_proposals);
  const campaignSeconds = recordScalar(campaign, campaign.runtime_cost?.campaign_seconds);
  const modelCost = recordScalar(
    campaign,
    campaign.runtime_cost?.model_cost_per_campaign ?? campaign.runtime_cost?.model_cost,
  );

  return (
    <section className="campaign" aria-label={`campaign ${campaign.campaign_id}`}>
      <header className="campaign-status">
        <div className="campaign-status__identity">
          <code className="candidate__id">{campaign.campaign_id}</code>
          <CampaignStatusChip status={displayStatus(campaign)} title={campaign.status_reason ?? null} />
        </div>
        <div className="campaign-status__stop">
          <span className="kv__note">stop reason</span>{" "}
          {stopReason === null ? <NotStated what="a stop reason" /> : <code>{stopReason}</code>}
        </div>
      </header>

      {campaign.status_reason === undefined || campaign.status_reason === null ? null : (
        <p className="campaign-status__reason">{campaign.status_reason}</p>
      )}

      <div className="tiles tiles--campaign">
        <StatTile
          label="Unique evals"
          value={
            uniqueEvaluations === null ? (
              <NotStated what="a unique-evaluation count" />
            ) : (
              <>{formatInteger(uniqueEvaluations)}</>
            )
          }
        />
        <StatTile
          label="Proposals"
          value={proposals === null ? <NotStated what="a proposal count" /> : <>{formatInteger(proposals)}</>}
        />
        <StatTile
          label="Campaign seconds"
          value={
            campaignSeconds === null ? (
              <NotStated what="a campaign duration" />
            ) : (
              <>
                <code>{renderScalar(campaignSeconds)}</code> s
              </>
            )
          }
        />
        <StatTile
          label="Model cost"
          value={
            modelCost === null ? (
              <NotStated what="a model cost" />
            ) : (
              <>
                <code>{renderScalar(modelCost)}</code> USD
              </>
            )
          }
        />
      </div>

      {inProgress ? <LiveLog campaign={campaign} running /> : null}

      <HypothesesSection
        campaign={campaign}
        trials={trials}
        candidates={candidates}
        foreign={foreign}
      />

      <Disclosure summary="Technical detail" className="panel-disclosure">
        <div className="detail-stack">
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

          <IdentityFields campaign={campaign} />

          {!inProgress && campaign.log_tail !== undefined && campaign.log_tail !== null ? (
            <LiveLog campaign={campaign} />
          ) : null}

          {campaign.record_state !== "present" ? <RecordAbsence campaign={campaign} /> : null}

          {campaign.campaign_id_matches_directory === false ? (
            <p className="state state--error">
              <strong>This record names a different campaign.</strong> Its directory is{" "}
              <code>{campaign.campaign_id}</code> and the record states <code>{campaign.stated_campaign_id}</code>. The
              two sources are shown as they disagree rather than resolved in either direction.
            </p>
          ) : null}

          {campaign.record_state === "present" ? (
            <>
              <BudgetSection campaign={campaign} />
              <RoundsSection campaign={campaign} />
              <ExitsTable campaign={campaign} />
              <FailureRows campaign={campaign} />
              <ReuseSection campaign={campaign} />
              <RuntimeCost campaign={campaign} />
              <CriticSection campaign={campaign} />
              <PromotionSection campaign={campaign} />
            </>
          ) : null}

          {candidates.length > 0 ? <AttemptsTable candidates={candidates} /> : null}
        </div>
      </Disclosure>
    </section>
  );
}

/** A number the record states, or null when the record is absent or does not carry it. */
function recordNumber(campaign: ChainCampaign, value: unknown): number | null {
  if (campaign.record_state !== "present") return null;
  return numberOrNull(value);
}

/** A non-numeric record value (an exact decimal string, a duration), or null when unstated. */
function recordScalar(campaign: ChainCampaign, value: unknown): unknown | null {
  if (campaign.record_state !== "present") return null;
  if (value === undefined || value === null || value === "") return null;
  return value;
}

/** The identity cells, whether or not a record exists; a missing cell is stated, never zeroed. */
function IdentityFields({ campaign }: { campaign: ChainCampaign }) {
  return (
    <Fields>
      <Field label="Code commit">
        {campaign.code_commit === null ? <NotStated what="a code commit" /> : <code>{campaign.code_commit}</code>}
      </Field>
      <Field label="Design">
        {campaign.design === null ? <NotStated what="a design" /> : <code>{campaign.design}</code>}
        {campaign.design_role === null ? null : <span className="kv__note">  |  role {campaign.design_role}</span>}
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
            {campaign.spec.sha256 === null ? "" : `  |  ${campaign.spec.sha256.slice(0, 12)}...`}
            {campaign.spec.status_required === null ? "" : `  |  requires ${campaign.spec.status_required}`}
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
          <code>{(campaign.world.generator_tables_hash ?? campaign.world.tables_world_hash ?? "").slice(0, 16)}...</code>
        )}
      </Field>
      <Field label="World kind">
        {campaign.world.world_kind === null ? <NotStated what="a world kind" /> : <code>{campaign.world.world_kind}</code>}
      </Field>
      <Field label="Record sha256">
        {campaign.record_sha256 === null ? (
          campaign.record_state === "absent" ? (
            <>record not written yet</>
          ) : (
            <NotStated what="a record digest" />
          )
        ) : (
          <code title={`record sha256 ${campaign.record_sha256}`}>{abbreviateDigest(campaign.record_sha256, 16)}</code>
        )}
      </Field>
      <Field label="Record state">
        <RecordStateChip state={campaign.record_state} />
      </Field>
    </Fields>
  );
}

/**
 * The bounded run.log tail.
 *
 * `running` controls whether the block reads as live. The default view renders it only for an
 * in-progress campaign; every other campaign's captured log lives inside Technical detail.
 */
function LiveLog({ campaign, running = false }: { campaign: ChainCampaign; running?: boolean }) {
  const log: ChainLogTail | null = campaign.log_tail ?? null;
  const reason = campaign.log_tail_reason ?? null;
  return (
    <div className="job__log job__log--compact">
      <h4 className="job__subhead">
        Run log{" "}
        {running ? <span className="chip chip--warn">running</span> : <span className="chip chip--none">not running</span>}
      </h4>
      {log === null ? (
        <p className="state state--none">
          no log captured for this run
          {reason === null ? "." : ` (${reason}).`}
        </p>
      ) : (
        <>
          <p className="kv__note">
            {log.bytes === null ? "size not stated" : `${formatInteger(log.bytes)} bytes`} | last written{" "}
            {log.mtime_utc ?? "not stated"} |{" "}
            {log.truncated ? "truncated: the head of the log is not shown" : "the whole log tail is shown"}
          </p>
          {log.text === "" ? (
            <p className="state state--none">The log exists and is empty - nothing has been written to it yet.</p>
          ) : (
            <pre className="job__log-text">{log.text}</pre>
          )}
        </>
      )}
    </div>
  );
}

/** The record's budget, its ceiling accounting, workers and cache. */
function BudgetSection({ campaign }: { campaign: ChainCampaign }) {
  return (
    <div className="runtime">
      <h4 className="job__subhead">Budget</h4>
      {campaign.budget === null ? (
        <p className="state state--none">The record states no budget block.</p>
      ) : (
        <Fields>
          <Field label="Budget, the record's own keys">
            <code>
              {Object.entries(campaign.budget.block)
                .map(([key, value]) => `${key} = ${renderScalar(value)}`)
                .join("  |  ")}
            </code>
          </Field>
        </Fields>
      )}
      <Fields>
        <Field label="Workers">
          {campaign.workers === null ? <NotStated what="a workers block" /> : <code>{JSON.stringify(campaign.workers)}</code>}
        </Field>
        <Field label="Panel cache">
          {campaign.cache === null ? <NotStated what="a cache block" /> : <code>{JSON.stringify(campaign.cache)}</code>}
        </Field>
      </Fields>
      <CeilingNote campaign={campaign} />
    </div>
  );
}

function PromotionSection({ campaign }: { campaign: ChainCampaign }) {
  return (
    <div className="runtime">
      <h4 className="job__subhead">Promotion</h4>
      {campaign.promotion === null ? (
        <p className="state state--none">The record states no promotion block.</p>
      ) : (
        <Fields>
          <Field label="R_b / I_b">
            <span className={`chip chip--${(campaign.promotion.R_b ?? 0) > 0 ? "warn" : "none"}`}>
              R_b = {campaign.promotion.R_b ?? "not stated"}
            </span>{" "}
            <span className="chip chip--none">I_b = {campaign.promotion.I_b ?? "not stated"}</span>
          </Field>
          <Field label="Final decision">
            {campaign.promotion.final_decision_reason === null ? (
              <NotStated what="a final-decision reason" />
            ) : (
              <code>{campaign.promotion.final_decision_reason}</code>
            )}
          </Field>
          <Field label="Final decision value">
            {campaign.promotion.final_decision === null ? (
              <NotStated what="a final decision" />
            ) : (
              <code>{renderScalar(campaign.promotion.final_decision)}</code>
            )}
          </Field>
        </Fields>
      )}
    </div>
  );
}

/**
 * The hypotheses the registry holds for this campaign, minimized.
 *
 * The default view is one compact row per variant: family, the strategy name the recorded source
 * states (or the attempt id), and a one-line score/source preview. Expanding a row reveals the
 * [G p.28] seven-field card, the declared parameters, the canonical DSL through the existing
 * renderer and the verbatim original proposal. Rows naming another campaign are withheld.
 */
function HypothesesSection({
  campaign,
  trials,
  candidates,
  foreign,
}: {
  campaign: ChainCampaign;
  trials: ConsoleResult<TrialsPayload>;
  candidates: Candidate[];
  foreign: number;
}) {
  const payload = trials.data;
  const filterCaveat =
    payload?.campaign_filter === undefined || payload.campaign_filter === null
      ? "The response states no campaign filter; every row was checked against this campaign id."
      : payload.campaign_filter.applied === false
        ? "The response states that the campaign filter was NOT applied; every row was checked against this campaign id."
        : null;

  return (
    <div className="runtime">
      <h4 className="job__subhead">Hypotheses</h4>

      {trials.endpointMissing ? (
        <p className="state state--error">
          <strong>The console service does not answer the campaign-filtered trials endpoint.</strong> Requested{" "}
          <code>/console/trials?campaign={campaign.campaign_id}</code>. The service may predate the filter.
        </p>
      ) : null}

      {trials.error !== null && !trials.endpointMissing ? (
        <p className="state state--error">
          <strong>The last read of this campaign&rsquo;s registry rows failed.</strong> {trials.error}
          {payload !== null ? " The last good document is still shown." : ""}
        </p>
      ) : null}

      {trials.loading && payload === null && !trials.endpointMissing ? (
        <p className="state state--loading">Reading the registry&rsquo;s proposals for this campaign...</p>
      ) : null}

      {payload !== null && !payload.available ? (
        <AbsentBlock
          headline="The registry could not be read"
          lines={[
            payload.reason === undefined ? "" : `Reason: ${payload.reason}.`,
            payload.error ?? "",
            "No hypothesis is shown, because the registry that would state it could not be opened.",
          ]}
        />
      ) : null}

      {payload?.available ? (
        <>
          {filterCaveat === null ? null : <p className="section__note">{filterCaveat}</p>}

          {foreign > 0 ? (
            <p className="state state--error">
              <strong>
                {formatInteger(foreign)} candidate row{foreign === 1 ? "" : "s"} {foreign === 1 ? "names" : "name"} another
                campaign.
              </strong>{" "}
              The row{foreign === 1 ? " is" : "s are"} withheld here rather than shown under{" "}
              <code>{campaign.campaign_id}</code>.
            </p>
          ) : null}

          {candidates.length === 0 ? (
            campaign.status === "in_progress" ? (
              <AbsentBlock
                headline="No proposal is recorded yet"
                lines={[
                  "This campaign is in progress. Proposals recorded from the next round appear here on a later poll.",
                  "No hypothesis, variant or DSL source is shown, because the registry holds none for this campaign yet. Nothing is reconstructed from the families or the run log.",
                ]}
              />
            ) : (
              <AbsentBlock
                headline="No proposal text is recorded for this campaign"
                lines={[
                  `the proposal text was not recorded for this campaign ${EM_DASH} recording landed after it ran`,
                  "No hypothesis, variant or DSL source is shown, because the registry holds none for this campaign. Nothing is reconstructed from the families, the run log or the campaign record.",
                ]}
              />
            )
          ) : (
            <div className="hypothesis-rows">
              {candidates.map((candidate) => (
                <Disclosure
                  key={candidate.attempt_id}
                  className="hypothesis-row"
                  summary={<HypothesisRowSummary candidate={candidate} />}
                >
                  <HypothesisDetail candidate={candidate} />
                </Disclosure>
              ))}
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

/** The compact row: family | variant name | one-line score/source preview. */
function HypothesisRowSummary({ candidate }: { candidate: Candidate }) {
  return (
    <span className="hypothesis-row__summary">
      <span className="hypothesis-row__family">{candidate.family ?? "family not stated"}</span>
      <span className="hypothesis-row__variant">{variantName(candidate)}</span>
      <span className="hypothesis-row__preview">{sourcePreview(candidate)}</span>
    </span>
  );
}

/** The strategy name the recorded source states, or the attempt id when it states none. */
function variantName(candidate: Candidate): string {
  return lineValue(sourceLines(candidate), "strategy") ?? candidate.attempt_id;
}

/** One line of the recorded source: its score line, else its first non-empty line. */
function sourcePreview(candidate: Candidate): string {
  const lines = sourceLines(candidate);
  const score = lineValue(lines, "score");
  const preview = score === null ? (lines[0] ?? "no source recorded") : `score: ${score}`;
  return preview.length > 96 ? `${preview.slice(0, 96)}...` : preview;
}

/** The source's non-empty lines. A display split only; the text is never parsed or evaluated. */
function sourceLines(candidate: Candidate): string[] {
  const text = candidate.canonical_dsl ?? candidate.original_proposal ?? "";
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line !== "");
}

/** A `key: value` line of the recorded source, by its key; never parses or evaluates it. */
function lineValue(lines: string[], key: string): string | null {
  const prefix = `${key}:`;
  for (const line of lines) {
    if (line.toLowerCase().startsWith(prefix)) return line.slice(prefix.length).trim();
  }
  return null;
}

/** The seven [G p.28] card fields, plus the identity/rationale scalars the registry row carries. */
const CARD_FIELDS: { key: string; label: string }[] = [
  { key: "what_is_predicted", label: "what is predicted" },
  { key: "over_what_horizon", label: "over what horizon" },
  { key: "why_the_effect_might_exist", label: "why the effect might exist" },
  { key: "why_it_survives_costs", label: "why it survives costs" },
  { key: "which_population", label: "which population" },
  { key: "what_would_refute_it", label: "what would refute it" },
  { key: "which_known_factor_could_explain_it", label: "which known factor could explain it" },
  { key: "mechanism", label: "mechanism" },
  { key: "expected_sign", label: "expected sign" },
  { key: "falsification_condition", label: "falsification condition" },
];

/** The expanded row: the hypothesis card, declared parameters and the recorded sources. */
function HypothesisDetail({ candidate }: { candidate: Candidate }) {
  return (
    <div className="hypothesis-detail">
      <p className="kv__note">
        hypothesis <code>{candidate.hypothesis_id}</code> | attempt <code>{candidate.attempt_id}</code> | recorded{" "}
        {candidate.created_at_utc} | <StateChip state={candidate.state} />
      </p>

      <Fields>
        {CARD_FIELDS.map((field) => {
          const value = cardField(candidate, field.key);
          return (
            <Field label={field.label} key={field.key}>
              {value.value === null ? <NotStated what={field.label} reason={value.reason} /> : <>{value.value}</>}
            </Field>
          );
        })}
        <Field label="Declared parameters and windows">
          <Parameters parameters={candidate.parameters} nullReasons={candidate.null_reasons} />
        </Field>
        <Field label="Evaluation reused">
          {candidate.evaluation_reused ? (
            <>
              <span className="chip chip--warn">yes</span> from{" "}
              <code>{candidate.reuses_evaluation_of ?? "a prior attempt the record does not name"}</code>
            </>
          ) : (
            <span className="chip chip--none">no - this attempt was evaluated</span>
          )}
        </Field>
      </Fields>

      {candidate.canonical_dsl === null ? (
        <AbsentBlock
          headline="No canonical DSL is recorded for this variant"
          lines={[
            "The trial_specification row carries no canonical_dsl for this attempt.",
            candidate.canonical_hash_reason_code === null
              ? ""
              : `The registry gives the reason: ${candidate.canonical_hash_reason_code}.`,
          ]}
        />
      ) : (
        <DslSource
          text={candidate.canonical_dsl}
          expectedHash={candidate.canonical_hash}
          hashReason={candidate.canonical_hash_reason_code}
        />
      )}

      {candidate.original_proposal === null ? null : (
        <details className="dsl__more">
          <summary>original_proposal (as recorded, verbatim)</summary>
          <p className="dsl__note">
            The proposal text the registry stored, shown without tokenizing or reflowing it. The canonical DSL above is
            the compiled form; this is the source the record says it came from.
          </p>
          <pre className="verbatim__pre">{candidate.original_proposal}</pre>
        </details>
      )}
    </div>
  );
}

/** The declared parameters, as the trial_specification row states them. */
function Parameters({
  parameters,
  nullReasons,
}: {
  parameters: unknown;
  nullReasons: Record<string, string> | null;
}) {
  if (parameters === null || parameters === undefined) {
    return <NotStated what="declared parameters" reason={nullReasons?.parameters ?? null} />;
  }
  if (typeof parameters === "object") {
    const entries: [string, unknown][] = Array.isArray(parameters)
      ? parameterEntries(parameters)
      : Object.entries(parameters as Record<string, unknown>);
    if (entries.length === 0) {
      return <>an empty table - the specification declares no tunable parameters</>;
    }
    return <code>{entries.map(([key, value]) => `${key} = ${renderScalar(value)}`).join("  |  ")}</code>;
  }
  return <code>{String(parameters)}</code>;
}

/**
 * A parameter table is stored as a mapping, a list of `[name, value]` pairs, or a list of objects
 * with a `name`/`key` and a `value`. All three are rendered by their own names; an unrecognised
 * list is shown positionally rather than guessed into a name.
 */
function parameterEntries(values: unknown[]): [string, unknown][] {
  const pairs: [string, unknown][] = [];
  for (const value of values) {
    if (Array.isArray(value) && value.length === 2 && typeof value[0] === "string") {
      pairs.push([value[0], value[1]]);
      continue;
    }
    if (value !== null && typeof value === "object") {
      const record = value as Record<string, unknown>;
      const name = typeof record.name === "string" ? record.name : typeof record.key === "string" ? record.key : null;
      if (name !== null) {
        pairs.push([name, record.value]);
        continue;
      }
    }
    return values.map((item, index) => [String(index), item]);
  }
  return pairs;
}

function renderScalar(value: unknown): string {
  if (value === null || value === undefined) return "not stated";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** One card field: the value the record states, or the reason it states none. */
function cardField(candidate: Candidate, field: string): { value: string | null; reason: string | null } {
  const entry: unknown = candidate.card?.[field];
  let raw: unknown;
  let reason: string | null = null;
  if (entry !== undefined && entry !== null && typeof entry === "object") {
    const record = entry as Record<string, unknown>;
    raw = record.value;
    reason = typeof record.null_reason === "string" ? record.null_reason : null;
  } else if (typeof entry === "string") {
    raw = entry;
  } else {
    raw = (candidate as unknown as Record<string, unknown>)[field];
  }

  const value = raw === undefined || raw === "" ? null : raw;
  const nullReasons = candidate.null_reasons ?? {};
  if (value === null && reason === null) {
    reason =
      nullReasons[field] ??
      nullReasons[`card.${field}`] ??
      nullReasons[`card.${field}.value`] ??
      null;
  }
  return {
    value: typeof value === "string" ? value : value === null ? null : JSON.stringify(value),
    reason,
  };
}

/** The attempts the registry holds for this campaign, one row each, no aggregation. */
function AttemptsTable({ candidates }: { candidates: Candidate[] }) {
  return (
    <div className="runtime">
      <h4 className="job__subhead">Attempts ({formatInteger(candidates.length)})</h4>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">attempt</th>
              <th scope="col">family</th>
              <th scope="col">outcome</th>
              <th scope="col">reused-of</th>
              <th scope="col">created (UTC)</th>
            </tr>
          </thead>
          <tbody>
            {candidates.map((candidate) => (
              <tr key={candidate.attempt_id}>
                <td>
                  <code>{candidate.attempt_id}</code>
                </td>
                <td>{candidate.family === null ? <span className="kv__note">not stated</span> : candidate.family}</td>
                <td>
                  <StateChip state={candidate.state} />
                </td>
                <td>
                  {candidate.evaluation_reused ? (
                    <code>{candidate.reuses_evaluation_of ?? "prior attempt not stated"}</code>
                  ) : (
                    <span className="kv__note">no - this attempt was evaluated</span>
                  )}
                </td>
                <td>{candidate.created_at_utc}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** The record's state, and only `absent` is "not produced yet". */
function RecordStateChip({ state }: { state: ChainCampaign["record_state"] }) {
  if (state === "present") return <span className="chip chip--pass">record read</span>;
  if (state === "absent") return <span className="chip chip--none">record not written yet</span>;
  if (state === "unparseable") return <span className="chip chip--fail">record not parseable</span>;
  return <span className="chip chip--fail">record not readable</span>;
}

/** Why a campaign's record is not on screen - said for the state it is in, never collapsed. */
function RecordAbsence({ campaign }: { campaign: ChainCampaign }) {
  const path = campaign.record_path;
  if (campaign.record_state === "absent") {
    return (
      <AbsentBlock
        headline="Not produced yet"
        lines={[
          `${path} does not exist.`,
          "The Phase-1 entry writes this record when the campaign ends (specs/p2_design.md sec.13.9), beside the campaign's world/. A campaign that is still running has a directory and no record yet.",
          "No block is shown as a zero: the record states nothing, because there is no record.",
        ]}
      />
    );
  }
  if (campaign.record_state === "unparseable") {
    return (
      <p className="state state--error">
        <strong>This record is not JSON.</strong> {campaign.record_error} The file is there - its digest is above - and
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

/** The declared-hypothesis ceiling's own accounting, when a refusal fired (sec.16.1). */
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
          <code>{ceiling.refused_by_ceiling ?? "not stated"}</code> - reconciling exactly (drawn = admitted + refused). The
          refused tail carries no attempt row and no registry state: it never became the campaign&rsquo;s attempt, and its
          evidence is the round row, the budget keys and the exits.
        </>
      ) : (
        <>
          The record states no ceiling-refusal keys: <code>hypothesis_proposals_drawn</code> /{" "}
          <code>_admitted</code> / <code>_refused_by_ceiling</code> are written <strong>exactly when a refusal fired</strong>{" "}
          (sec.16.1), so this campaign is one that stayed under its declared ceiling.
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
          The record states no rounds block. A campaign that declares a single round has none <em>by design</em> - the
          block is the loop&rsquo;s own evidence, and it exists exactly when the loop is a loop (sec.14, sec.16.3) - so the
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
                <code>drawn == admitted + refused_by_ceiling</code>, <code>reviewed == admitted</code> (sec.16.3).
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
                        <td>{row.index === null ? "-" : formatInteger(row.index)}</td>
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
                            <span className="kv__note">-</span>
                          ) : (
                            <code>
                              {Object.entries(row.rejected_per_check)
                                .map(([check, count]) => `${check} ${count}`)
                                .join("  |  ")}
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
          (specs/p2_design.md sec.13.9), so its absence here means the record predates it - not that no proposal left the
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

/** The evidence behind each failed evaluation - the record's own rows. */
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
                  <td>{row.attempt_id === null ? <span className="kv__note">-</span> : <code>{row.attempt_id}</code>}</td>
                  <td>{row.family ?? <span className="kv__note">-</span>}</td>
                  <td>
                    {row.canonical_hash === null ? (
                      <span className="kv__note">-</span>
                    ) : (
                      <code title={row.canonical_hash}>{row.canonical_hash.slice(0, 18)}...</code>
                    )}
                  </td>
                  <td>{row.code === null ? <span className="kv__note">-</span> : <code>{row.code}</code>}</td>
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
        {campaign.critic_version === null ? null : <span className="kv__note"> |  {campaign.critic_version}</span>}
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
                        <td>{row.attempt_id === null ? <span className="kv__note">-</span> : <code>{row.attempt_id}</code>}</td>
                        <td>{row.family ?? <span className="kv__note">-</span>}</td>
                        <td>{row.variant ?? <span className="kv__note">-</span>}</td>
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

/** The `reuse` block (sec.15), including the resolver's own miss breakdown (sec.16.5). */
function ReuseSection({ campaign }: { campaign: ChainCampaign }) {
  const reuse = campaign.reuse;
  return (
    <div className="runtime">
      <h4 className="job__subhead">Evaluation reuse</h4>
      {reuse === null ? (
        <p className="state state--none">
          The record states no reuse block. It is written <em>exactly</em> when the campaign was run with
          prior-evaluation reuse declared (sec.15), so its absence means this campaign declared none - not that it reused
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
                <span className="kv__note">none stated - the record reused at least one evaluation</span>
              ) : (
                <code>{reuse.reason}</code>
              )}
            </Field>
          </Fields>
          {reuse.misses === null ? (
            <p className="section__note">
              The record states no <code>misses</code> breakdown. The resolver writes it after the run (sec.16.5), so a record
              written before it existed states none - and zero reuse then carries only the single reason above.
            </p>
          ) : (
            <p className="section__note">
              The resolver&rsquo;s own counts: {Object.entries(reuse.misses).map(([key, count]) => `${key} = ${count}`).join("  |  ")}{" "}
              - the three miss reasons are what a bare zero could not tell apart.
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
                      <td>{row.attempt_id === null ? <span className="kv__note">-</span> : <code>{row.attempt_id}</code>}</td>
                      <td>
                        {row.canonical_hash === null ? (
                          <span className="kv__note">-</span>
                        ) : (
                          <code title={row.canonical_hash}>{row.canonical_hash.slice(0, 18)}...</code>
                        )}
                      </td>
                      <td>{row.trial_id === null ? <span className="kv__note">-</span> : <code>{row.trial_id}</code>}</td>
                      <td>
                        {row.prior_attempt_id === null ? <span className="kv__note">-</span> : <code>{row.prior_attempt_id}</code>}
                      </td>
                      <td>
                        {row.prior_campaign_id === null ? (
                          <span className="kv__note">-</span>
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
 * beside it - never a zero. When the whole block is null the panel names the field and says which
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
            <>is present and null - which is what a certified-runner record carries -</>
          ) : (
            <>is absent from the record -</>
          )}{" "}
          so this is a measurement that does not exist, not a measurement of zero. The Phase-1 real campaign entry fills
          the block with measured terms (specs/p2_design.md sec.16.4); the certified C6 paths pass no measurements.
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
