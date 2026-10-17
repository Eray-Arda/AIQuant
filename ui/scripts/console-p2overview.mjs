/**
 * The Phase-1 search overview: totals, averages, the funnel and per-campaign rows.
 *
 * ## One source, and no second derivation of registry statistics
 *
 * This module computes ONLY from `readChain()`'s payload - the campaign records under
 * `data/reports/phase1/P1-REAL-<id>/record.json` plus that root's directory listing. It never
 * imports `node:sqlite`, never opens the registry and never re-derives a registry statistic. PD61
 * (`docs/plan_phase1.md`) makes the UI a read-only view that recalculates no statistic; the
 * registry's own counts remain the Trials panel's, and the evaluated-hash union remains the
 * registry's (`console-p2chain.mjs` states the same refusal).
 *
 * ## Derivations (every number names its record key)
 *
 *  - `proposed` = `budget.hypothesis_proposals` (the proposals that entered the pipeline);
 *  - `admitted` = `budget.hypothesis_proposals_admitted`, falling back to `rounds.admitted`;
 *  - `drawn` = `budget.hypothesis_proposals_drawn`, falling back to `rounds.drawn`;
 *  - `refused_by_ceiling` = `budget.hypothesis_proposals_refused_by_ceiling`; the three ceiling
 *    keys are written exactly when a refusal fired (specs/p2_design.md section 16.1), so a present
 *    `budget` without them contributes a genuine 0;
 *  - `unique_evaluations_used` = `budget.unique_evaluations_used`;
 *  - `evaluations_completed` / `evaluations_failed` = the `stages[]` row named `evaluation`; the
 *    `evaluation_failures` rows cross-check `failed` and a disagreement is reported as lacking,
 *    never resolved by picking a side;
 *  - `primary_arrivals` = the length of `primary_test_evidence` when the record states the array;
 *    a record that states `reached_primary_test: true` without the array (0009 predates the field)
 *    is lacking; a record that states neither is a genuine 0;
 *  - `promotions` = `promotion.R_b`;
 *  - `compile_refusals` = the sum of `pipeline_exits` counts whose key starts `compile_refused`;
 *    `feasibility_refusals` = keys starting `feasibility_screen`; `cost_screen_exits` = keys
 *    starting `cost_screen`. An absent key is a genuine 0 because the map classifies every
 *    proposal exactly once (specs/p2_design.md section 13.9);
 *  - `reuse_reused` = `reuse.evaluations_reused`; `reuse_rate` = sum(reused) /
 *    sum(`reuse.misses.resolutions`);
 *  - `campaign_seconds`, `evaluation_seconds`, `model_cost`, `usd_upper_bound` =
 *    `runtime_cost.campaign_seconds`, `.evaluation_seconds`, `.model_cost_per_campaign`,
 *    `.usd_upper_bounds.total`;
 *  - `rounds_count` = `rounds.count`; a record without a `rounds` block took the certified
 *    one-round path (the block is written only when more than one round ran), so it counts 1;
 *    `stop_reason` = `rounds.stop_reason`, null when the record carries no block;
 *  - `campaigns.recorded` = campaigns whose `record.json` parsed; `in_progress` = campaign
 *    directories with no record yet; `total` = directories listed. A record that exists but cannot
 *    be read is neither and keeps its own `status` in `per_campaign` (the three need not sum).
 *
 * ## Null is never zero
 *
 * Every aggregate is `{value, records_lacking, reason}`. A missing term is never counted as zero:
 * sums and means are computed over the records that state the value and carry the rest in
 * `records_lacking` with a `partial:` reason (a total the viewer can trust for its stated
 * coverage); only an aggregate NO record states is null, with its reason. The population is the
 * parsed records: an in-progress campaign is counted in `campaigns.in_progress` and never folded
 * into a total. Exact decimal strings from the records
 * are summed with BigInt scaled arithmetic (no float); means are rounded half-even to 6 decimal
 * places (the records' own seconds/money scale), and a count mean is a 6-decimal string. Ratios
 * (`per_evaluation.*`, `reuse_rate`) are the ratio of the summed terms; a zero denominator is
 * null with its reason, never 0.
 *
 * READ-ONLY: this module computes from an in-memory payload and creates no file.
 */

/** The stage prefixes the record's own `pipeline_exits` map uses. */
export const EXIT_PREFIXES = {
  compile_refusals: "compile_refused",
  feasibility_refusals: "feasibility_screen",
  cost_screen_exits: "cost_screen",
};

/** The aggregate keys, in the contract's order. */
export const TOTAL_KEYS = [
  "proposed",
  "admitted",
  "drawn",
  "refused_by_ceiling",
  "unique_evaluations_used",
  "evaluations_completed",
  "evaluations_failed",
  "primary_arrivals",
  "promotions",
  "compile_refusals",
  "feasibility_refusals",
  "cost_screen_exits",
  "reuse_reused",
  "campaign_seconds",
  "evaluation_seconds",
  "model_cost",
  "usd_upper_bound",
  "rounds",
];

/** The funnel stages, in the order the counts should be read (drawn >= admitted >= proposed ...). */
export const FUNNEL_STAGES = [
  "drawn",
  "admitted",
  "proposed",
  "evaluations_completed",
  "primary_arrivals",
  "promotions",
];

/** The decimal places of a derived mean/ratio (the records' own seconds/money scale). */
export const DERIVED_DECIMAL_PLACES = 6;

/**
 * Build the `/console/p2overview` payload from a `readChain()` result.
 *
 * @param {object} chain the payload `readChain()` returned
 * @param {{as_of_utc?: string}} [options]
 * @returns {object} the fixed contract described in the module docstring
 */
export function buildP2Overview(chain, { as_of_utc: asOfUtc = new Date().toISOString() } = {}) {
  const available = chain?.available === true;
  const campaigns = available && Array.isArray(chain.campaigns) ? chain.campaigns : [];
  const recorded = campaigns.filter((campaign) => campaign.status === "recorded");
  const rows = recorded.map(deriveCampaign);

  if (!available) {
    const reason = `the Phase-1 chain is not available: ${chain?.reason ?? "unknown"}`;
    const totals = {};
    for (const key of TOTAL_KEYS) totals[key] = nullAggregate(reason);
    return {
      as_of_utc: asOfUtc,
      campaigns: { recorded: null, in_progress: null, total: null },
      totals,
      averages: {
        per_campaign: { cost: nullAggregate(reason), seconds: nullAggregate(reason), evaluations: nullAggregate(reason) },
        per_evaluation: { seconds: nullAggregate(reason), cost: nullAggregate(reason) },
        reuse_rate: nullAggregate(reason),
      },
      funnel: FUNNEL_STAGES.map((stage) => ({ stage, count: null, reason })),
      exits_by_stage: null,
      per_campaign: [],
    };
  }

  const totals = {};
  totals.proposed = countSum(rows, "proposed", "budget.hypothesis_proposals");
  totals.admitted = countSum(rows, "admitted", "budget.hypothesis_proposals_admitted / rounds.admitted");
  totals.drawn = countSum(rows, "drawn", "budget.hypothesis_proposals_drawn / rounds.drawn");
  totals.refused_by_ceiling = countSum(
    rows,
    "refused_by_ceiling",
    "budget.hypothesis_proposals_refused_by_ceiling",
  );
  totals.unique_evaluations_used = countSum(
    rows,
    "unique_evaluations_used",
    "budget.unique_evaluations_used",
  );
  totals.evaluations_completed = countSum(
    rows,
    "evaluations_completed",
    "the evaluation stage row's evaluations_completed",
  );
  totals.evaluations_failed = countSum(
    rows,
    "evaluations_failed",
    "the evaluation stage row's evaluations_failed",
  );
  totals.primary_arrivals = countSum(
    rows,
    "primary_arrivals",
    "primary_test_evidence rows (0 when the record states no test arrival)",
  );
  totals.promotions = countSum(rows, "promotions", "promotion.R_b");
  totals.compile_refusals = countSum(
    rows,
    "compile_refusals",
    "pipeline_exits compile_refused:*",
  );
  totals.feasibility_refusals = countSum(
    rows,
    "feasibility_refusals",
    "pipeline_exits feasibility_screen:*",
  );
  totals.cost_screen_exits = countSum(
    rows,
    "cost_screen_exits",
    "pipeline_exits cost_screen:*",
  );
  totals.reuse_reused = countSum(rows, "reuse_reused", "reuse.evaluations_reused");
  totals.campaign_seconds = decimalSum(rows, "campaign_seconds", "runtime_cost.campaign_seconds");
  totals.evaluation_seconds = decimalSum(
    rows,
    "evaluation_seconds",
    "runtime_cost.evaluation_seconds",
  );
  totals.model_cost = decimalSum(rows, "model_cost", "runtime_cost.model_cost_per_campaign");
  totals.usd_upper_bound = decimalSum(
    rows,
    "usd_upper_bound",
    "runtime_cost.usd_upper_bounds.total",
  );
  totals.rounds = countSum(rows, "rounds_count", "rounds.count (1 when the block is absent)");

  const averages = {
    per_campaign: {
      cost: decimalMean(rows, "model_cost", "runtime_cost.model_cost_per_campaign"),
      seconds: decimalMean(rows, "campaign_seconds", "runtime_cost.campaign_seconds"),
      evaluations: countMean(rows, "unique_evaluations_used", "budget.unique_evaluations_used"),
    },
    per_evaluation: {
      seconds: ratioOf(rows, "evaluation_seconds", "unique_evaluations_used", {
        numeratorSource: "runtime_cost.evaluation_seconds",
        denominatorSource: "budget.unique_evaluations_used",
        numeratorIsDecimal: true,
        emptyReason: "no recorded campaign measured evaluation seconds against a unique evaluation",
        zeroReason: "the recorded campaigns evaluated no unique specification; a per-evaluation rate has no denominator",
      }),
      cost: ratioOf(rows, "model_cost", "unique_evaluations_used", {
        numeratorSource: "runtime_cost.model_cost_per_campaign",
        denominatorSource: "budget.unique_evaluations_used",
        numeratorIsDecimal: true,
        emptyReason: "no recorded campaign measured model cost against a unique evaluation",
        zeroReason: "the recorded campaigns evaluated no unique specification; a per-evaluation rate has no denominator",
      }),
    },
    reuse_rate: ratioOf(rows, "reuse_reused", "reuse_resolutions", {
      numeratorSource: "reuse.evaluations_reused",
      denominatorSource: "reuse.misses.resolutions",
      numeratorIsDecimal: false,
      emptyReason: "no recorded campaign states the reuse block",
      zeroReason: "the recorded campaigns resolved no reuse candidate; a reuse rate has no denominator",
    }),
  };

  const funnel = FUNNEL_STAGES.map((stage) => ({
    stage,
    count: totals[stage].value,
    reason: totals[stage].reason,
  }));

  return {
    as_of_utc: asOfUtc,
    campaigns: {
      recorded: recorded.length,
      in_progress: campaigns.filter((campaign) => campaign.status === "in_progress").length,
      total: campaigns.length,
    },
    totals,
    averages,
    funnel,
    exits_by_stage: exitsByStage(recorded),
    per_campaign: campaigns.map(perCampaignRow),
  };
}

/* ------------------------------------------------------------------------------------------------ */
/* The per-campaign row and its derivation                                                            */

/** One campaign's derivable cells, from the chain row's own summarized record blocks. */
function deriveCampaign(campaign) {
  const budget = campaign.budget && isObject(campaign.budget.block) ? campaign.budget.block : null;
  const rounds = isObject(campaign.rounds) ? campaign.rounds : null;
  const evaluations = isObject(campaign.evaluations) ? campaign.evaluations : null;
  const runtime = isObject(campaign.runtime_cost) ? campaign.runtime_cost : null;
  const reuse = isObject(campaign.reuse) ? campaign.reuse : null;
  const promotion = isObject(campaign.promotion) ? campaign.promotion : null;
  const exits = isObject(campaign.exits) ? campaign.exits : null;

  let evaluationsFailed = evaluations === null ? null : numberOrNull(evaluations.failed);
  if (
    evaluationsFailed !== null &&
    Array.isArray(campaign.evaluation_failures) &&
    campaign.evaluation_failures.length !== evaluationsFailed
  ) {
    // two record sources disagree: neither is silently chosen
    evaluationsFailed = null;
  }

  let primaryArrivals;
  if (campaign.keys?.primary_test_evidence === true) {
    primaryArrivals = numberOrNull(campaign.primary_test_evidence_rows);
  } else if (campaign.reached_primary_test === true) {
    // the record says it reached the primary test but predates the evidence array (0009): the
    // number of arrivals is not stated, so it is lacking, never 0
    primaryArrivals = null;
  } else {
    primaryArrivals = 0;
  }

  return {
    campaign_id: campaign.campaign_id,
    status: typeof campaign.status === "string" ? campaign.status : null,
    record_sha256: stringOrNull(campaign.record_sha256),
    proposed: budget === null ? null : numberOrNull(budget.hypothesis_proposals),
    admitted:
      budget !== null && numberOrNull(budget.hypothesis_proposals_admitted) !== null
        ? numberOrNull(budget.hypothesis_proposals_admitted)
        : rounds === null
          ? null
          : numberOrNull(rounds.admitted),
    drawn:
      budget !== null && numberOrNull(budget.hypothesis_proposals_drawn) !== null
        ? numberOrNull(budget.hypothesis_proposals_drawn)
        : rounds === null
          ? null
          : numberOrNull(rounds.drawn),
    // the schema's own zero: the three ceiling keys are written exactly when a refusal fired
    refused_by_ceiling:
      budget === null ? null : numberOrNull(budget.hypothesis_proposals_refused_by_ceiling) ?? 0,
    unique_evaluations_used: budget === null ? null : numberOrNull(budget.unique_evaluations_used),
    evaluations_completed: evaluations === null ? null : numberOrNull(evaluations.completed),
    evaluations_failed: evaluationsFailed,
    primary_arrivals: primaryArrivals,
    promotions: promotion === null ? null : numberOrNull(promotion.R_b),
    compile_refusals: exits === null ? null : exitCount(exits, EXIT_PREFIXES.compile_refusals),
    feasibility_refusals:
      exits === null ? null : exitCount(exits, EXIT_PREFIXES.feasibility_refusals),
    cost_screen_exits: exits === null ? null : exitCount(exits, EXIT_PREFIXES.cost_screen_exits),
    reuse_reused: reuse === null ? null : numberOrNull(reuse.evaluations_reused),
    reuse_resolutions:
      reuse === null || !isObject(reuse.misses) ? null : numberOrNull(reuse.misses.resolutions),
    campaign_seconds: runtime === null ? null : decimalOrNull(runtime.campaign_seconds),
    evaluation_seconds: runtime === null ? null : decimalOrNull(runtime.evaluation_seconds),
    model_cost: runtime === null ? null : decimalOrNull(runtime.model_cost_per_campaign),
    usd_upper_bound:
      runtime === null || !isObject(runtime.usd_upper_bounds)
        ? null
        : decimalOrNull(runtime.usd_upper_bounds.total),
    rounds_count: rounds === null ? 1 : numberOrNull(rounds.count) ?? 1,
    stop_reason: rounds === null ? null : stringOrNull(rounds.stop_reason),
  };
}

/** One contract row: the derivable fields of a recorded campaign, or a stated absence. */
function perCampaignRow(campaign) {
  if (campaign.status !== "recorded") {
    return {
      campaign_id: campaign.campaign_id,
      status: typeof campaign.status === "string" ? campaign.status : null,
      rounds_count: null,
      stop_reason: null,
      proposed: null,
      admitted: null,
      drawn: null,
      unique_evaluations_used: null,
      evaluations_completed: null,
      evaluations_failed: null,
      primary_arrivals: null,
      promotions: null,
      compile_refusals: null,
      feasibility_refusals: null,
      cost_screen_exits: null,
      reuse_reused: null,
      campaign_seconds: null,
      evaluation_seconds: null,
      model_cost: null,
      usd_upper_bound: null,
      record_sha256: stringOrNull(campaign.record_sha256),
    };
  }
  const derived = deriveCampaign(campaign);
  return {
    campaign_id: derived.campaign_id,
    status: derived.status,
    rounds_count: derived.rounds_count,
    stop_reason: derived.stop_reason,
    proposed: derived.proposed,
    admitted: derived.admitted,
    drawn: derived.drawn,
    unique_evaluations_used: derived.unique_evaluations_used,
    evaluations_completed: derived.evaluations_completed,
    evaluations_failed: derived.evaluations_failed,
    primary_arrivals: derived.primary_arrivals,
    promotions: derived.promotions,
    compile_refusals: derived.compile_refusals,
    feasibility_refusals: derived.feasibility_refusals,
    cost_screen_exits: derived.cost_screen_exits,
    reuse_reused: derived.reuse_reused,
    campaign_seconds: derived.campaign_seconds,
    evaluation_seconds: derived.evaluation_seconds,
    model_cost: derived.model_cost,
    usd_upper_bound: derived.usd_upper_bound,
    record_sha256: derived.record_sha256,
  };
}

/** The sum of a record's `pipeline_exits` row counts whose key starts with `prefix`. */
function exitCount(exits, prefix) {
  if (!Array.isArray(exits.rows)) return null;
  let total = 0;
  for (const row of exits.rows) {
    if (isObject(row) && typeof row.key === "string" && row.key.startsWith(prefix)) {
      const count = numberOrNull(row.count);
      if (count === null) return null;
      total += count;
    }
  }
  return total;
}

/** The stage-prefix counts summed over the recorded records; null if any record lacks the map. */
function exitsByStage(recorded) {
  const lacking = recorded.filter((campaign) => !isObject(campaign.exits)).map((c) => c.campaign_id);
  if (lacking.length > 0) return null;
  const totals = {};
  for (const campaign of recorded) {
    for (const [stage, count] of Object.entries(campaign.exits.by_stage)) {
      const value = numberOrNull(count);
      if (value === null) continue;
      totals[stage] = (totals[stage] ?? 0) + value;
    }
  }
  return totals;
}

/* ------------------------------------------------------------------------------------------------ */
/* Aggregates                                                                                         */

function nullAggregate(reason) {
  return { value: null, records_lacking: [], reason };
}

function lackingAggregate(ids, reason) {
  return { value: null, records_lacking: [...ids], reason };
}

/**
 * The reason a summed aggregate is PARTIAL: it covers the records that state the value and names
 * the rest. A missing term is never counted as a zero - it is excluded and surfaced, so the total
 * is honest about its coverage rather than either null for one old record or silently short.
 */
function partialReason(source, statedCount, totalCount, ids) {
  return (
    `partial: ${source} is summed over the ${statedCount} of ${totalCount} recorded campaigns ` +
    `that state it; not stated by: ${ids.join(", ")}`
  );
}

function countSum(rows, key, source) {
  if (rows.length === 0) {
    return nullAggregate(`no recorded campaign states ${source}`);
  }
  const lacking = [];
  let total = 0;
  for (const row of rows) {
    const value = numberOrNull(row[key]);
    if (value === null) {
      lacking.push(row.campaign_id);
      continue;
    }
    total += value;
  }
  const stated = rows.length - lacking.length;
  if (stated === 0) return lackingAggregate(lacking, `${source} is not stated by: ${lacking.join(", ")}`);
  if (lacking.length > 0) {
    return { value: total, records_lacking: lacking, reason: partialReason(source, stated, rows.length, lacking) };
  }
  return { value: total, records_lacking: [], reason: null };
}

function decimalSum(rows, key, source) {
  if (rows.length === 0) {
    return nullAggregate(`no recorded campaign states ${source}`);
  }
  const lacking = [];
  const parsed = [];
  for (const row of rows) {
    const value = parseDecimal(row[key]);
    if (value === null) {
      lacking.push(row.campaign_id);
      continue;
    }
    parsed.push(value);
  }
  const stated = rows.length - lacking.length;
  if (stated === 0) return lackingAggregate(lacking, `${source} is not stated by: ${lacking.join(", ")}`);
  if (lacking.length > 0) {
    return {
      value: sumParsedDecimals(parsed),
      records_lacking: lacking,
      reason: partialReason(source, stated, rows.length, lacking),
    };
  }
  return { value: sumParsedDecimals(parsed), records_lacking: [], reason: null };
}

function decimalMean(rows, key, source) {
  const sum = decimalSum(rows, key, source);
  if (sum.value === null) return sum;
  const stated = rows.length - sum.records_lacking.length;
  const parsed = rows.map((row) => parseDecimal(row[key])).filter((entry) => entry !== null);
  const scale = Math.max(0, ...parsed.map((entry) => entry.scale));
  let total = 0n;
  for (const entry of parsed) {
    const scaled = entry.digits * 10n ** BigInt(scale - entry.scale);
    total += entry.negative ? -scaled : scaled;
  }
  return {
    value: divideScaled(total, BigInt(stated) * 10n ** BigInt(scale), DERIVED_DECIMAL_PLACES),
    records_lacking: sum.records_lacking,
    reason: sum.reason,
  };
}

function countMean(rows, key, source) {
  const sum = countSum(rows, key, source);
  if (sum.value === null) return sum;
  const stated = rows.length - sum.records_lacking.length;
  return {
    value: divideScaled(BigInt(sum.value), BigInt(stated), DERIVED_DECIMAL_PLACES),
    records_lacking: sum.records_lacking,
    reason: sum.reason,
  };
}

/**
 * A ratio of two summed terms, both stated by every recorded campaign.
 *
 * `numeratorIsDecimal` says whether the numerator's per-record values are the record's exact
 * decimal strings (seconds/cost) or plain integer counts (reuse).
 */
function ratioOf(rows, numeratorKey, denominatorKey, options) {
  if (rows.length === 0) return nullAggregate(options.emptyReason);
  const lacking = rows
    .filter(
      (row) =>
        row[numeratorKey] === null ||
        row[numeratorKey] === undefined ||
        row[denominatorKey] === null ||
        row[denominatorKey] === undefined,
    )
    .map((row) => row.campaign_id);
  if (lacking.length > 0) {
    return lackingAggregate(
      lacking,
      `${options.numeratorSource} / ${options.denominatorSource} is not stated by: ${lacking.join(", ")}`,
    );
  }
  let numeratorTotal;
  let numeratorScale = 0;
  if (options.numeratorIsDecimal) {
    const parsed = [];
    for (const row of rows) {
      const entry = parseDecimal(row[numeratorKey]);
      if (entry === null) {
        return lackingAggregate(
          [row.campaign_id],
          `${options.numeratorSource} is not an exact decimal in: ${row.campaign_id}`,
        );
      }
      parsed.push(entry);
    }
    numeratorScale = Math.max(0, ...parsed.map((entry) => entry.scale));
    numeratorTotal = 0n;
    for (const entry of parsed) {
      const scaled = entry.digits * 10n ** BigInt(numeratorScale - entry.scale);
      numeratorTotal += entry.negative ? -scaled : scaled;
    }
  } else {
    numeratorTotal = 0n;
    for (const row of rows) {
      const value = numberOrNull(row[numeratorKey]);
      if (value === null) {
        return lackingAggregate(
          [row.campaign_id],
          `${options.numeratorSource} is not an integer in: ${row.campaign_id}`,
        );
      }
      numeratorTotal += BigInt(value);
    }
  }
  let denominatorTotal = 0n;
  for (const row of rows) {
    const value = numberOrNull(row[denominatorKey]);
    if (value === null) {
      return lackingAggregate(
        [row.campaign_id],
        `${options.denominatorSource} is not an integer in: ${row.campaign_id}`,
      );
    }
    denominatorTotal += BigInt(value);
  }
  if (denominatorTotal === 0n) return nullAggregate(options.zeroReason);
  return {
    value: divideScaled(
      numeratorTotal,
      denominatorTotal * 10n ** BigInt(numeratorScale),
      DERIVED_DECIMAL_PLACES,
    ),
    records_lacking: [],
    reason: null,
  };
}

/* ------------------------------------------------------------------------------------------------ */
/* Exact decimal arithmetic (BigInt only; no float ever touches a published value)                    */

/** `{negative, digits, scale}` for an exact decimal string, or null for anything else. */
function parseDecimal(text) {
  if (typeof text !== "string") return null;
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text);
  if (match === null) return null;
  const fraction = match[3] ?? "";
  return {
    negative: match[1] === "-",
    digits: BigInt(match[2] + fraction),
    scale: fraction.length,
  };
}

/** A scaled BigInt as a plain decimal string with exactly `scale` fraction digits. */
function formatScaled(value, scale) {
  const negative = value < 0n;
  const absolute = negative ? -value : value;
  const text = absolute.toString().padStart(scale + 1, "0");
  const whole = text.slice(0, text.length - scale);
  const fraction = scale === 0 ? "" : `.${text.slice(text.length - scale)}`;
  return `${negative ? "-" : ""}${whole}${fraction}`;
}

/** The exact sum of parsed decimals, at the widest input scale. */
function sumParsedDecimals(entries) {
  const scale = Math.max(0, ...entries.map((entry) => entry.scale));
  let total = 0n;
  for (const entry of entries) {
    const scaled = entry.digits * 10n ** BigInt(scale - entry.scale);
    total += entry.negative ? -scaled : scaled;
  }
  return formatScaled(total, scale);
}

/**
 * `(numerator / 10^numeratorScale) / denominator`, rounded half-even to `outScale` digits.
 *
 * This is the one rounding in the module, and it is declared: half-even at 6 decimal places.
 */
function divideScaled(numerator, denominator, outScale) {
  if (denominator === 0n) return null;
  const negative = (numerator < 0n) !== (denominator < 0n);
  const absNumerator = numerator < 0n ? -numerator : numerator;
  const absDenominator = denominator < 0n ? -denominator : denominator;
  const factor = 10n ** BigInt(outScale);
  let quotient = (absNumerator * factor) / absDenominator;
  const remainder = (absNumerator * factor) % absDenominator;
  if (
    remainder * 2n > absDenominator ||
    (remainder * 2n === absDenominator && quotient % 2n === 1n)
  ) {
    quotient += 1n;
  }
  return formatScaled(negative ? -quotient : quotient, outScale);
}

/* ------------------------------------------------------------------------------------------------ */

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringOrNull(value) {
  return typeof value === "string" ? value : null;
}

function numberOrNull(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function decimalOrNull(value) {
  return parseDecimal(value) === null ? null : value;
}
