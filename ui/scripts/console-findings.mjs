/**
 * The findings: what the programme has PROMOTED, shortlisted, and what the holdout said
 * (the Findings panel's data layer).
 *
 * Every element here is DERIVED FROM A RECORD — a registry row, a campaign record, or the Gate C
 * record. Nothing is recomputed: a promoted candidate is a `trial_attempt` row whose state is
 * `frozen_for_validation` (or a later state), and the shortlist is the `frozen_families` /
 * `held_families` arrays the campaign record itself publishes.
 *
 * ## Three honest-absent states this module must not blur
 *
 * The repository genuinely does not contain three of the things the Findings panel is about, and
 * each absence has a DIFFERENT reason. Collapsing them into one "not produced yet" would be the
 * exact failure the console exists to avoid, so each is reported with its own reason:
 *
 *  1. **The holdout receipt** is not a file at all. The sealed boundary writes it as rows in the
 *     registry (`holdout_access_receipt`, plus a `holdout_access`/`exposed` event). It is therefore
 *     read from the registry, and when there are no rows the panel says no read has been recorded —
 *     which is *correct* for 0C, because the real holdout is never read in Phase 0C (PD51).
 *  2. **The shortlist freeze record** (PD58/P3) is declared in the plan with no writer and no path
 *     anywhere in the repository. The families it would freeze ARE published today, inside each
 *     campaign record, and that is what the panel shows — with the P3 obligation named as unmet.
 *  3. **The Phase-1 / discovery record** (P6) is likewise declared with no builder, no path and no
 *     schema. The panel states that plainly and offers nothing that could be mistaken for one.
 */
import { PROMOTED_STATES } from "./console-registry.mjs";

/** The reasons, verbatim, so the UI and this module cannot drift. */
export const ABSENT_REASONS = {
  shortlistFreeze: "the P3 shortlist freeze record has no writer and no path in the repository yet",
  discoveryRecord: "the P6 Phase-1 record has no builder, no path and no schema in the repository yet",
  holdoutNotRead: "the real holdout is never read in Phase 0C (PD51); no read has been recorded",
};

/** The holdout access statuses the sealed boundary declares (`HoldoutAccessStatus`). */
export const HOLDOUT_STATUSES = ["never_used", "used", "exhausted"];

/** The shortlist cap ([G p.28]): at most three families. */
export const SHORTLIST_CAP = 3;

/**
 * Assemble the Findings payload from the registry snapshot and the campaign records.
 *
 * Both inputs are the objects their own readers returned, so this function performs no I/O and is
 * trivially unit-testable against fixture-shaped inputs.
 */
export function readFindings({ trials, campaigns, discoveryRecord = null }) {
  const candidates = trials?.available === true ? trials.candidates : [];
  const records = campaigns?.available === true ? campaigns.records : [];

  // 1. Promoted candidates: the registry's own state, one of the three promotion states.
  const promoted = candidates
    .filter((candidate) => PROMOTED_STATES.includes(candidate.state))
    .map((candidate) => ({
      attempt_id: candidate.attempt_id,
      trial_id: candidate.trial_id,
      campaign_id: candidate.campaign_id,
      family: candidate.family,
      state: candidate.state,
      canonical_hash: candidate.canonical_hash,
      canonical_dsl: candidate.canonical_dsl,
      created_at_utc: candidate.created_at_utc,
      gate_values: candidate.gate_values,
      rejection_reasons: candidate.rejection_reasons,
      parent_ids: candidate.parent_ids,
    }));

  // 2. The shortlist as the campaign records publish it, plus the stage row that counts it.
  const shortlist = records.map((record) => {
    const stage = Array.isArray(record.stages)
      ? record.stages.find((row) => row !== null && typeof row === "object" && row.name === "shortlist_cap") ?? null
      : null;
    return {
      campaign_id: record.campaign_id,
      design: record.design,
      cap: stage?.cap ?? SHORTLIST_CAP,
      shortlist_reaching: stage?.reaching ?? null,
      frozen_families: record.frozen_families,
      held_families: record.held_families,
      frozen_families_count: stage?.frozen_families ?? null,
      held_for_shortlist_cap: stage?.held_for_shortlist_cap ?? null,
      shortlist_reason: "shortlist_cap_held",
    };
  });

  // 3. The holdout: receipts and their events, straight from the registry.
  const receipts = trials?.available === true ? trials.holdout_receipts : [];
  const holdoutEvents = (trials?.available === true ? trials.campaign_events : []).filter(
    (event) => event.entity_type === "holdout_access",
  );
  const holdout = {
    recorded_reads: receipts.length,
    receipts,
    exposure_events: holdoutEvents,
    // The status is a statement about the record, not about the world: with no rows, no read has
    // been recorded, and the panel must not upgrade that to "the holdout is untouched".
    status: receipts.length === 0 ? "never_used" : "used",
    status_basis:
      receipts.length === 0
        ? "no holdout_access_receipt row exists in this registry, so no holdout read has been recorded"
        : `${receipts.length} holdout_access_receipt row(s) are recorded in this registry`,
    never_used_reason: receipts.length === 0 ? ABSENT_REASONS.holdoutNotRead : null,
  };

  // 4. The declared-but-unbuilt records. Reported as absent-with-reason, never searched for by
  //    guesswork: a path this console invented would be a lie the moment it failed to exist.
  const absent = [
    {
      what: "The shortlist freeze record (P3, PD58)",
      reason: ABSENT_REASONS.shortlistFreeze,
      where_the_data_is: "reports? no — inside each campaign record: `frozen_families`, `held_families`, and stages[7] `shortlist_cap`",
      authority: "docs/plan_phase1.md P3",
    },
    {
      what: "The Phase-1 / discovery record (P6)",
      reason: ABSENT_REASONS.discoveryRecord,
      where_the_data_is: null,
      authority: "docs/plan_phase1.md P6",
    },
  ];
  if (discoveryRecord !== null) {
    absent.pop();
  }

  return {
    promoted: {
      states: PROMOTED_STATES,
      count: promoted.length,
      candidates: promoted,
      // The state vocabulary comes from the registry's own machine, so the panel can say what the
      // other states are without inventing them.
      source: trials?.available === true ? "trial_attempt.outcome, restricted to the promotion states" : null,
    },
    shortlist,
    holdout,
    discovery_record: discoveryRecord,
    absent,
    sources: {
      registry: trials?.available === true ? trials.source : null,
      registry_available: trials?.available === true,
      registry_reason: trials?.available === true ? null : trials?.reason ?? null,
      campaigns_available: campaigns?.available === true,
      campaigns_reason: campaigns?.available === true ? null : campaigns?.reason ?? null,
      campaigns_source: campaigns?.available === true ? campaigns.source : null,
    },
  };
}
