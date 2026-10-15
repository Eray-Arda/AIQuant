/**
 * Small synthetic documents that follow the REAL artifact schemas.
 *
 * Deliberately tiny: each fixture carries the fields the corresponding panel reads, with the
 * real key names, the real nesting and the real value shapes (including the encoded-number
 * forms). Nothing here is copied from a production artifact — the PB2 audit is 7 MiB and the
 * PB5 report will be up to 24 MiB, and neither belongs in the repository.
 */

export const gateARecord = {
  schema_version: 1,
  record_type: "gate_a",
  phase: "0A",
  record_status: "awaiting_controller_signature",
  conclusions: {
    engine_pass: {
      verdict: "PASS",
      requirement: "The shared engine reconstructs the fixtures within tolerance.",
      tolerance_source: "specs/calibration_spec.yaml (FROZEN_v2, D66; tolerance D51)",
      verdict_basis: "Twelve committed oracles re-ran and agreed.",
      conditions: [
        {
          id: "fixtures_within_tolerance",
          requirement: "Every fixture matches within 1e-10.",
          evidence: [{ kind: "check", pointer: "reports/wp11/accounting_factors.json" }],
        },
      ],
    },
  },
  gate_ledger: {
    a1: {
      gate: "A1: arithmetic",
      required_evidence: "Cash/holdings fixtures, corporate actions, drifted turnover, repeatable outputs",
      decision_if_missing: "Stop shared-engine work until corrected.",
      verdict: "satisfied",
      verdict_basis: "270,130 checks passed.",
      decision_if_missing_triggered: false,
      evidence: [{ kind: "test_suite", pointer: "tests/unit/engine" }],
      narrow_exceptions: ["L-U-L2"],
    },
    a2: {
      gate: "A2: information",
      required_evidence: "Versioned filings, as-of joins, future-perturbation tests",
      decision_if_missing: "Limit or exclude fundamental-factor claims.",
      verdict: "satisfied",
      verdict_basis: "PIT tests green.",
      decision_if_missing_triggered: false,
      evidence: [],
      narrow_exceptions: ["E1"],
    },
    a3: {
      gate: "A3: comparison",
      required_evidence: "Fixed recipes, common-date plots, discrepancy attribution",
      decision_if_missing: "Mark the relevant factor unresolved; do not tune it to fit.",
      verdict: "partially_satisfied_with_exception",
      verdict_basis: "Matched inputs unavailable for OSAP.",
      decision_if_missing_triggered: false,
      evidence: [{ kind: "artifact", pointer: "reports/wp12/packet.json" }],
      narrow_exceptions: ["E2", "E3", "L-OSAP"],
    },
  },
  exceptions: [
    {
      id: "E1",
      source: "docs/exceptions.md",
      register_row: true,
      opened_on: "2026-10-05",
      missing_evidence: "OSAP benchmark unavailable.",
      claim_prevented: "No fundamental-factor headline.",
      work_still_permitted: "Price-factor work continues.",
      fallback: "Report the gap.",
      closure_condition: "OSAP access restored.",
      gate_wp: "A2, A3 / WP4, WP7, WP11",
      closed_on: null,
      closure_evidence: null,
      on_page_one: true,
    },
    {
      id: "L-U21",
      source: "specs/wp13_design.md",
      register_row: false,
      opened_on: "2026-10-05",
      missing_evidence: "U21 leaves segment combination undecided.",
      claim_prevented: "No account-level Sharpe.",
      work_still_permitted: "Per-segment statistics.",
      fallback: "Publish per segment.",
      closure_condition: "U21 resolved.",
      gate_wp: "A3 / WP3, WP12",
      closed_on: null,
      closure_evidence: null,
      on_page_one: true,
    },
  ],
  decision: {
    outcome: "accept_gate_a_with_documented_limitations",
    outcome_basis: "A1 and A2 satisfied; A3 partial under a documented exception.",
    a_row_verdicts: { a1: "satisfied", a2: "satisfied", a3: "partially_satisfied_with_exception" },
    a_rows_with_an_open_exception: ["a3"],
    decision_if_missing_triggered: [],
    insufficient_evidence_rule: "Missing evidence is never a pass.",
    reproducibility_rule: "Two runs must agree byte for byte.",
    signed_by_controller: false,
  },
  limitations: {
    record_requirement: "The record states what it cannot claim.",
    independent_review_claimed: false,
    u21_no_combination:
      "no account-level Sharpe, drawdown or turnover is combined (U21 withheld, D73); the net panel's own statement is None",
  },
  sign_offs: [
    { role: "data_reviewer", scope: "Data acquisition and licensing.", evidence: ["reports/wp4/audit"], signature_status: "CONTROLLER-SIGNOFF-REQUIRED", signed_by: null, signed_on_utc: null },
    { role: "final_reviewer", scope: "Whole record.", evidence: ["reports/gate_a/gate_a.json"], signature_status: "CONTROLLER-SIGNOFF-REQUIRED", signed_by: null, signed_on_utc: null },
  ],
  prohibited_claims: [{ id: "P1", statement: "No claim of profitable trading.", authority: "[G p.2]" }],
  determinism: {
    regeneration_sha256: "935033ec62c3eedfb2c0b80eea0bac65e56dec49f4c4f64db00992ceac1dd4cc",
    bit_identical: true,
    content_assertions_passed: true,
    note: "Digest of the record without its own determinism block.",
  },
  source_manifest: {
    code_commit: "d598dc846f14f0954410480a2c1d02c4f2a88df4",
    code_source_sha256: "9e9e52f3ffc4b01f596b3b99a8b4b4ad01e133db91eb9b53fbe5fcb8acd57fb0",
    python_version: "3.11.6",
    calibration_spec: { path: "specs/calibration_spec.yaml", status: "FROZEN_v2", canonical_sha256: "edd299110667d446383824bbe3f6aa76f94522e9d549cc14f583ccfbab43cfba" },
    equity_release: { version: "v1-f9b3a9622d064ce3" },
    sec_submissions: { ciks: 6508, complete: true },
  },
  enduring_rule: "every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history",
};

export const wp12Packet = {
  schema: "wp12_reconciliation_packet_v1",
  scope: "the equity reconciliation packet (Gate A3, [G p.12])",
  header: {
    run_kind: "committed_reports",
    generated_by: "aiquant.recon.packet",
    code_commit: "7ecd470778444d98eac6ba8112d9359690ad2d59",
    code_source_sha256: "aa",
    input_precision: "decimal34",
    calibration_spec: { path: "specs/calibration_spec.yaml", status: "FROZEN_v2", sha256: "edd29911" },
    bootstrap: { block_length_months: 6, method: "moving-block bootstrap", n_resamples: 10000, seed: 20261012 },
  },
  comparison: {
    members: {
      rolling_correlation: {
        rule: "window 36 months",
        by_factor: {
          momentum: {
            tracks: {
              "1": {
                ECONOMIC_FACTOR_SPREAD: {
                  status: "computed",
                  window_obs: 36,
                  n_points: 11,
                  full_sample_correlation: { decimal: "0.909026894532554", decimal_is_exact: false, decimal_significant_digits: 25 },
                  last_window_correlation: { decimal: "0.933951078799931", decimal_is_exact: false },
                },
              },
            },
          },
        },
      },
      regression_beta_alpha_with_uncertainty: {
        by_factor: {
          momentum: {
            tracks: {
              "1": {
                ECONOMIC_FACTOR_SPREAD: {
                  status: "computed",
                  point_estimate: { alpha: { decimal: "0.00629268486374552", decimal_is_exact: false }, beta: { decimal: "1.03746309893323", decimal_is_exact: false } },
                  uncertainty: {
                    level: "0.95",
                    n_resamples: 10000,
                    ci_beta: { lower: { decimal: "0.947491262817442", decimal_is_exact: false }, upper: { decimal: "1.20760012112598", decimal_is_exact: false } },
                    ci_alpha: { lower: { decimal: "-0.00380051643029239", decimal_is_exact: false }, upper: { decimal: "0.00441561334097769", decimal_is_exact: false } },
                  },
                },
              },
            },
          },
        },
      },
      mean_and_volatility_ratios: {
        by_factor: {
          momentum: {
            tracks: {
              "1": {
                ECONOMIC_FACTOR_SPREAD: {
                  status: "computed",
                  mean_ratio: { decimal: "0.98", decimal_is_exact: false },
                  vol_ratio: { decimal: "1.02", decimal_is_exact: false },
                  mean_benchmark: { decimal: "0.01", decimal_is_exact: false },
                  mean_candidate: { decimal: "0.0098", decimal_is_exact: false },
                },
              },
            },
          },
        },
      },
    },
  },
  net_panel: {
    panel: "net",
    status: "computed",
    no_headline_selected: true,
    combination: {
      unresolved: "U21",
      status: "withheld",
      segments_reported_separately: true,
      reason:
        "conventions v1.3 U21 (D73) leaves how labelled segments of one account are combined for Sharpe, drawdown and turnover UNDECIDED; every statistic of the [G p.20] packet is published per segment",
    },
    summary: {
      runs: 36,
      complete_runs: 36,
      unavailable_runs: 0,
      segments: 72,
      flat_segments: 36,
      not_fully_flat_segments: 0,
      unavailable_months: 48,
      headline_available: false,
      headline_note: "No headline is selected.",
      end_of_sample_liquidation: "Liquidated at the final close.",
      engine_raises: { total: 0, by_code: {}, recorded_not_swallowed: true, policy: "recorded" },
      gross_results: { academic_path_label: "ACADEMIC_CLOSE_TO_CLOSE_GROSS", reported_separately: false, reason: "no gross series is published" },
    },
    accounts: [
      {
        factor: "momentum",
        portfolio_label: "ECONOMIC_FACTOR_SPREAD",
        cost_scenario: { key: "1x", multiplier: 1 },
        recovery_variant: { fraction: "1", is_headline: false },
        path: "NEXT_OPEN_EXECUTION",
        precision: "decimal34",
        status: "complete",
        identical_by_construction: false,
        labels: ["cost_scenario"],
        engine_raises: [],
        account: {
          assets: 2939,
          sessions: 1225,
          sessions_published: 1225,
          daily_observations: 1225,
          daily_series_sha256: "sha256:842b59646e7f2eafb2ec69118787886e9ce03585c1fc24f6e4842f8c3e2c7ef4",
          first_session: "2016-01-04",
          last_session: "2020-11-20",
          final_equity: { decimal: "1491297.210146468", decimal_is_exact: true, fraction: "745648605073234256865960636735287/500000000000000000000000000" },
          final_cash: { decimal: "1000000", decimal_is_exact: true, fraction: "1000000" },
          total_execution_costs: { decimal: "1234.5", decimal_is_exact: true, fraction: "2469/2" },
          total_borrow: { decimal: "0", decimal_is_exact: true, fraction: "0" },
          total_dividends: { decimal: "10", decimal_is_exact: true, fraction: "10" },
          ledger_identity: { max_abs_residual: "0", rule: "sum of cash flows equals final cash" },
          note: "U21 is unresolved so nothing is combined.",
        },
        segments: [
          {
            segment_id: 0,
            tag: "ECONOMIC_FACTOR_SPREAD",
            start_equity: { decimal: "1000000", decimal_is_exact: true, fraction: "1000000" },
            end_equity: { decimal: "1491297.2", decimal_is_exact: true, fraction: "7456486/5" },
            return: { decimal: "0.491297", decimal_is_exact: false, fraction_chars: 1468, fraction_sha256: "eda4f939e7837e57f9f98a4b709de42aed9b588c9e7314176668ab5679159590" },
            maximum_drawdown: { amount_usd: { decimal: "12345.6", decimal_is_exact: true, fraction: "61728/5" }, fraction_of_peak: { decimal: "0.02", decimal_is_exact: true, fraction: "1/50" } },
            sharpe: { annualised: null, reason: "zero_standard_deviation", observations: 1225 },
            not_fully_flat: false,
          },
        ],
      },
    ],
  },
  limitations: ["No headline is selected (D55)."],
};

export const accountPerformance = {
  schema: "runner_phase2b_account_v1",
  scope: "the account panel",
  spec_status: "FROZEN_v2",
  spec_sha256: "edd299110667d446383824bbe3f6aa76f94522e9d549cc14f583ccfbab43cfba",
  header: { code_commit: "df25dc38", calibration_spec: { sha256: "edd29911" } },
  summary: {
    runs: 36,
    complete_runs: 36,
    unavailable_runs: 0,
    segments: 72,
    flat_segments: 36,
    not_fully_flat_segments: 0,
    unavailable_months: 48,
    headline_available: false,
    headline_note: "no headline selects a scenario",
    engine_raises: { total: 0, by_code: {}, recorded_not_swallowed: true, policy: "recorded" },
  },
  segment_combination: {
    unresolved: "U21",
    status: "withheld",
    segments_reported_separately: true,
    reason: "how labelled segments of one account combine is undecided",
  },
  accounts: [
    {
      factor: "momentum",
      portfolio_label: "ECONOMIC_FACTOR_SPREAD",
      cost_scenario: { key: "1x", multiplier: 1 },
      recovery_variant: { fraction: "1", is_headline: false },
      status: "complete",
      account: {
        sessions: 1225,
        daily_observations: 1225,
        daily_series_sha256: "sha256:842b59646e7f2eafb2ec69118787886e9ce03585c1fc24f6e4842f8c3e2c7ef4",
        final_equity: { decimal: "1491297.210146468", decimal_is_exact: true, fraction: "745648605073234256865960636735287/500000000000000000000000000" },
      },
    },
  ],
  limitations: "no account-level GROSS series is published.",
};

export const runnerPerformance = {
  schema: "runner_phase2a_performance_v1",
  scope: "the academic gross path",
  header: {
    code_commit: "f64ab484",
    path_label: "ACADEMIC_CLOSE_TO_CLOSE_GROSS",
    detail: { path: "data/reports/runner/performance_detail.parquet", rows: 79542, sha256: "aa" },
  },
  cumulative: {
    momentum: [
      {
        recovery_fraction: "1.0",
        points: [
          { decision_date: "2021-01-31", cumulative_spread: { decimal: "0.01", decimal_is_exact: false }, cumulative_funded: { decimal: "0.008", decimal_is_exact: false }, status: "computed" },
          { decision_date: "2021-02-28", cumulative_spread: { decimal: "0.494764912121859", decimal_is_exact: false, fraction_chars: 82773, fraction_sha256: "3baf33f5ec1acd4cbbfd230a069687922da8d4545dce678a3361a9fe1672584d" }, cumulative_funded: { decimal: "0.4", decimal_is_exact: false }, status: "computed" },
        ],
      },
    ],
  },
  limitations: ["missing is never zero"],
};

export const runnerCounts = {
  schema: "runner_phase1_counts_v2",
  scope: "no return, spread or performance number is computed or published",
  header: { code_commit: "ed7f2a91" },
  summary: {
    n_months: 59,
    first_month: { U: 3998, decision_date: "2020-11-30", post_screen_N: 1200 },
    last_month: { U: 4200, decision_date: "2025-09-30", post_screen_N: 1300 },
    post_screen_N_min: 1100,
    post_screen_N_max: 1400,
    open_cases: {},
  },
  months: [
    {
      decision_date: "2020-11-30",
      U: 3998,
      gate: { universe_count: 1200, pre_exclusions: 400, calibration_spec_sha256: "edd29911" },
      lowvol: {
        eligible_count: 1200,
        signal_distribution: {
          count: 1200,
          min: { decimal: "-0.09", decimal_is_exact: false, fraction: "-1/11" },
          median: { decimal: "-0.0323551649144460", decimal_is_exact: false, fraction: "-46511987642918892700004167/1437544446641101595225499378" },
          max: { decimal: "0.08", decimal_is_exact: false },
          median_rule: "even",
          middle_values: [],
        },
      },
      momentum: {
        eligible_count: 1200,
        signal_distribution: { count: 1200, min: { decimal: "-0.05", decimal_is_exact: false }, median: { decimal: "0.001", decimal_is_exact: false }, max: { decimal: "0.07", decimal_is_exact: false } },
      },
    },
  ],
};

export const pb2Universe = {
  schema: "pb2_universe_audit_v1",
  header: {
    dataset: {
      instruments: 1051,
      decisions: 2376,
      first_decision_day: "2020-03-31",
      last_decision_day: "2026-10-01",
      membership_log: { file: "membership_log.jsonl.gz", default_directory: "data/reports/pb2", rows: 2497176, sha256: "e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a" },
    },
    spec: { path: "specs/crypto_spec.yaml", sha256: "d58e347592fde1213bde411282e6788e5e65fbc84b16c9a10cb0efb157475b45", status: "FROZEN_v2" },
    inputs: {
      exchange_info: "920ed47417d1094b924c608753e8ca0e32f2ccc343a894a674c90ac15049c44b",
      funding_archive_manifest: "4f7ebe8358127d7b4ff4dcc0dca27ea9b2d5adcbeed645207cdf7f7c5c8fa7b8",
    },
    parameters: { "eligibility.max_contracts": 50, "eligibility.median_daily_quote_volume_min": "10000000" },
  },
  contract_family_counts: {
    instruments: { crypto_perpetual: 769, quarterly: 4, tradifi_perpetual: 213, unknown: 65 },
    excluded_by_reason: { non_crypto_contract_type: 213, not_perpetual_dated_delivery: 4 },
    rule: "crypto perps and dated-delivery crypto only",
  },
  instruments: [
    {
      instrument_id: "binance_usdm:0GUSDT",
      symbol: "0GUSDT",
      contract_family: "crypto_perpetual",
      archive_family: "perpetual",
      status: "TRADING",
      metadata_source: "current_exchange_info",
      onboard_date_utc: "2025-09-17T15:45:00Z",
      tick_size: "0.0001",
      lot_step: "1",
      min_notional: "5",
    },
  ],
  coverage: [
    {
      instrument_id: "binance_usdm:0GUSDT",
      symbol: "0GUSDT",
      first_period: "2025-09",
      last_period: "2026-09",
      rows: 379,
      usable_days: 378,
      unusable_days: 1,
      klines: true,
      klines_files: 13,
      marks: true,
      mark_files: 13,
      funding: true,
      funding_files: 13,
      absent_days_by_reason: { no_trade: 16 },
    },
  ],
  per_decision: [
    {
      decision_day: "2020-03-31",
      counts: { instruments_screened: 1051, eligible: 3, excluded: 1048, candidates_passing_every_condition_before_the_top_50_cut: 3, excluded_by_the_top_50_cut: 0, not_computable_median_count: 1027 },
      excluded_notional: { contributor_count: 21, value_usd: "158697399614469/400000" },
      turnover: null,
      benchmark: { status: "suspended", reason: "fewer_than_min_qualifying_contracts" },
    },
  ],
  bias_diagnostic: {
    headline_universe: "reconstructed",
    label: "diagnostic_only",
    statement: "the current-survivor versus reconstructed-universe comparison is a bias diagnostic",
    survivor_basis: "current exchangeInfo only",
    metadata_tiers: { current_exchange_info: "tier 1", archive_derived: "tier 2" },
  },
  definitions: { membership: "the eligible set per decision day" },
  limitations: ["Diagnostic only: never an alternative to select by Sharpe ([G p.14])."],
};

export const pb5Baselines = {
  header: {
    report: "pb5_crypto_baselines",
    spec_path: "specs/crypto_spec.yaml",
    spec_status: "FROZEN_v2",
    spec_file_sha256: "a".repeat(64),
    spec_canonical_json_sha256: "b".repeat(64),
    code_commit: "fc7da34" + "0".repeat(33),
    code_commit_short: "fc7da34",
    source_digest: "c".repeat(64),
    venue: "binance_usdm (linear stablecoin-margined perpetuals; [G p.13])",
    sample_dates: "2020-01-01 .. 2026-09-30",
    decision_days: 3,
    starting_equity_usd: "1000000",
    verdict_label: "VENUE ADAPTATION (venue, sample and specification version stated)",
    fill_convention: "PD20/D83: the open of the first hourly bar opening one hour after the 00:00 UTC decision",
  },
  baselines: {
    trend: {
      label: "trend",
      precision: "decimal34",
      starting_equity_usd: "1000000",
      denominator_usd: "1000000",
      denominator_label: "time-average equity",
      daily_net_account_returns: [
        "26/25",
        { decimal: "0.494764912121859", decimal_is_exact: false, fraction_chars: 82773, fraction_sha256: "3baf33f5ec1acd4cbbfd230a069687922da8d4545dce678a3361a9fe1672584d" },
        "-13/100",
      ],
      no_cost_daily_net_returns: ["1/100", "9/20", "-1/10"],
      funding: ["0", "1/1000", "-1/1000"],
      trading_costs: ["1/1000", "1/1000", "1/1000"],
      equity_usd: ["1000000", { fraction_sha256: "d".repeat(64) }, "1010000"],
      gross_pnl: ["1/100", "9/20", "-1/10"],
      exposure: { gross: ["1", "1", "1"], net: ["1", "0.5", "-0.5"] },
      turnover: ["1/10", "1/10", "1/10"],
      drawdown: { max_drawdown: "1/50", max_drawdown_duration_days: "12", start: "2021-01-01", end: "2021-01-13" },
      missing_data_decisions: [{ day: "2021-06-01", instrument_id: "binance_usdm:XUSDT", reason_code: "outage" }],
      eligible_count: { "2021-01-01": 3, "2021-01-02": 3, "2021-01-03": 3 },
      cost_scenarios: { x1: ["1/1000", "1/1000", "1/1000"], no_cost: ["0", "0", "0"] },
      costs_by_component: { fee: "1/2000", half_spread: "1/5000", impact: "1/10000" },
    },
    xsmom: {
      label: "xsmom",
      precision: "decimal34",
      daily_net_account_returns: ["1/100", "2/100", "-1/100"],
      no_cost_daily_net_returns: ["1/100", "2/100", "-1/100"],
      funding: ["0", "0", "0"],
      trading_costs: ["0", "0", "0"],
      equity_usd: ["1000000", "1010000", "1030000"],
      drawdown: { max_drawdown: "0", max_drawdown_duration_days: "0", start: "", end: "" },
      missing_data_decisions: [],
      eligible_count: { "2021-01-01": 3, "2021-01-02": 3, "2021-01-03": 3 },
      cost_scenarios: { x1: ["0", "0", "0"] },
    },
  },
  packets: {
    trend: {
      cumulative_equity: { usd: "1010000", return: "1/100", starting_equity_usd: "1000000", denominator_usd: "1000000", denominator_label: "time-average equity" },
      maximum_drawdown_and_duration: { max_drawdown: "1/50", duration_days: 12, start: "2021-01-01", end: "2021-01-13", denominator: "time-average equity" },
      worst_day_and_week: { worst_day: "-3/100", worst_day_date: "2021-03-12", worst_week: "-5/100", worst_week_start: "2021-03-08" },
      daily_mean_and_standard_deviation: { mean: "1/1000", std: "1/100", n_days: 3 },
      sharpe_with_uncertainty: { sharpe: "1/5", stderr: "1/10", n_days: 3 },
    },
    xsmom: {
      cumulative_equity: { usd: "1030000", return: "3/100" },
      maximum_drawdown_and_duration: { max_drawdown: "0", duration_days: 0, start: null, end: null },
      worst_day_and_week: { worst_day: "-1/100", worst_day_date: "2021-02-01", worst_week: "-1/100", worst_week_start: "2021-02-01" },
      daily_mean_and_standard_deviation: { mean: "1/100", std: "1/50", n_days: 3 },
      sharpe_with_uncertainty: { sharpe: "1/2", stderr: "1/20", n_days: 3 },
    },
  },
  labels: { verdict: "VENUE ADAPTATION", benchmark: "the equal-weight venue benchmark" },
  forbidden_label_absent: true,
  comparators: {
    btc_buy_and_hold: { instrument_id: "binance_usdm:BTCUSDT", two_point_return: "1/2" },
    cash: { days: ["2021-01-01"], daily_returns: ["0"], cumulative_return: "0" },
  },
  exceptions: [
    {
      id: "E4",
      missing_evidence: "PB2 metadata confidence.",
      claim_prevented: "No claim of a fully reconstructed universe.",
      work_still_permitted: "Baseline work continues.",
      fallback: "Report the tier.",
      closure_condition: "Archive metadata complete.",
    },
  ],
  enduring_rule: "every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history",
};

export const pb5Freeze = {
  spec_path: "specs/crypto_spec.yaml",
  spec_status: "FROZEN_v2",
  spec_file_sha256: "a".repeat(64),
  spec_canonical_json_sha256: "b".repeat(64),
  code_commit: "fc7da34" + "0".repeat(33),
  code_commit_short: "fc7da34",
  frozen_at_utc: "2026-10-12T10:50:40.123Z",
  frozen_before_search: true,
  baselines: {
    trend: { module: "baselines/trend.py", canonical_hash: "e".repeat(64), module_expected: "src/aiquant/crypto/baselines/trend.py" },
    xsmom: { module: "baselines/xsmom.py", canonical_hash: "f".repeat(64), module_expected: "src/aiquant/crypto/baselines/xsmom.py" },
  },
  cost_scenario_label: "declared conservative cost scenario (PD10)",
  annualization_convention: "252 sessions per year",
  denominators: { trend: "time-average equity" },
};

/** The funding_coverage block is added ONLY when the run recorded settlement holes. */
export const pb5BaselinesWithFundingHoles = {
  ...pb5Baselines,
  header: {
    ...pb5Baselines.header,
    funding_coverage: {
      definition:
        "the settlements the run's own funding reads touched: found = the D98 marks the venue's tape carries, expected = found + the documented holes",
      baselines: {
        trend: { settlements_found: 118, settlements_missing: 2, settlements_expected: 120, coverage: "118/120", holes_listed_in: "the mark-provenance sidecar (settlement_holes rows)" },
      },
    },
  },
};

export const gateBRecord = {
  schema_version: 1,
  record_type: "gate_b",
  phase: "0B",
  record_status: "awaiting_controller_signature",
  gate_ledger: {
    b1: {
      gate: "B1: market data",
      required_evidence: "Historical symbols, eligibility ledger, gap classification",
      decision_if_missing: "Restrict the sample or market branch explicitly.",
      verdict: "partially_satisfied_with_exception",
      verdict_basis: "E4 remains open on metadata confidence.",
      decision_if_missing_triggered: false,
      evidence: [{ kind: "artifact", pointer: "reports/pb2/universe.json", detail: "the PB2 audit" }],
      narrow_exceptions: ["E4"],
    },
    b2: {
      gate: "B2: mechanics",
      required_evidence: "Funding/mark/fee ledger, contract rounding, independent replay",
      decision_if_missing: "Block crypto strategy promotion.",
      verdict: "satisfied",
      verdict_basis: "The independent replay agreed to 5.9e-11.",
      decision_if_missing_triggered: false,
      evidence: [],
      narrow_exceptions: [],
    },
  },
  engine_agreement: { verdict: "pass", largest_residual: "5.9e-11", note: "unexplained residuals block promotion" },
  baseline_verdicts: [{ id: "trend", verdict: "published" }],
  decision: {
    outcome: "accept_gate_b_with_documented_limitations",
    outcome_basis: "B2 satisfied; B1 partial under E4.",
    b_row_verdicts: { b1: "partially_satisfied_with_exception", b2: "satisfied" },
    b_rows_with_an_open_exception: ["b1"],
    decision_if_missing_triggered: [],
    insufficient_evidence_rule: "Missing evidence is never a pass.",
    reproducibility_rule: "Two runs must agree byte for byte.",
    phase_question: "Does the engine account correctly for the target crypto market?",
    phase_product: "Historical universe, crypto baselines, event ledger",
    signed_by_controller: false,
  },
  exceptions: [
    {
      id: "E4",
      missing_evidence: "PB2 metadata confidence.",
      claim_prevented: "No claim of a fully reconstructed universe.",
      work_still_permitted: "Baseline work continues.",
      fallback: "Report the tier.",
      closure_condition: "Archive metadata complete.",
      on_page_one: true,
    },
  ],
  sign_offs: [
    { role: "data_reviewer", checklist: "PB2 and PB5.", signature_status: "CONTROLLER-SIGNOFF-REQUIRED", name: null, date: null },
  ],
  determinism: { regeneration_sha256: "1".repeat(64), bit_identical: true, content_assertions_passed: true },
  enduring_rule: "every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history",
};

export const gateCRecord = {
  schema_version: 1,
  record_type: "gate_c",
  status: "proceed_to_phase_1_at_certified_budget",
  spec: { path: "specs/search_spec.yaml", status: "FROZEN_v1", sha256: "9".repeat(64) },
  code_commit: "2".repeat(40),
  seed_manifest_sha256: "3".repeat(64),
  partition_lock: {
    first_discovery_date: "2020-01-01",
    market_data_cutoff: "2026-09-30",
    validation_start: "2024-01-01",
    validation_end: "2025-03-31",
    holdout_start: "2025-04-01",
    holdout_end: "2026-09-30",
    coverage_evidence_digest: "a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165",
  },
  gates: {
    c1: { required_evidence: "Forbidden operators and sealed-path access fail safely", decision_if_missing: "Block all real search.", verdict: "pass", evidence: "26,880 shuffle rows, 0 undetected" },
    c2: { required_evidence: "Fresh-seed campaign bounds, planted-signal recovery", decision_if_missing: "Repair or retain a smaller certified budget.", verdict: "pass", evidence: "4/4 designs pass" },
  },
  certification: {
    decided_per_design: true,
    pooled_reported_for_information_only: true,
    designs: [
      { design: "zero_edge", campaigns: 100, failures: 4, bound_upper_95: "0.0921", bound_method: "exact_one_sided_95_clopper_pearson", passes: true },
      { design: "broken_link", campaigns: 100, failures: 5, bound_upper_95: "0.1032", bound_method: "exact_one_sided_95_clopper_pearson", passes: true },
    ],
    pooled: { campaigns: 400, failures: 20, bound_upper_95: "0.0712" },
  },
  campaigns_reaching_primary_test: 400,
  power: {
    runs_per_cell: 100,
    ci_method: "clopper_pearson",
    pass_at_1x_merne: true,
    cells: [
      { planted_multiple_of_merne: "1", horizon_days: 5, runs: 100, recovery: "0.83", ci_lower: "0.74", ci_upper: "0.90", pass_rule_applies: true },
    ],
  },
  accounting_fixtures_verdict: "pass",
  structural_traps_verdict: "pass",
  runtime_and_cost: { runtime_hours: 8.8, cost_note: "measured on a slice first" },
  certified_budget: { unique_evaluations_max: 500, hypothesis_family_count: 6, neighborhood_size: 12, phase_1_relation: "real_search_budget_must_match_null" },
  exceptions: [],
  sign_offs: [
    { role: "statistical_reviewer", checklist: "Certification and power.", signature_status: "CONTROLLER-SIGNOFF-REQUIRED", name: null, date: null },
  ],
  limitations: { sealed_historical_test_statement: "A sealed historical test controls project access but cannot establish that a model had no prior knowledge.", independent_review_claimed: false },
  s_item_evidence: { S1: { status: "satisfied", pointer: "reports/gate_c/evidence/S1.json" } },
  determinism: { manifest_sha256: "4".repeat(64), regeneration_hash: "5".repeat(64), bit_identical: true, content_assertions_passed: true },
  enduring_rule: "every reported return must connect to a known data version, a permitted decision, an actual simulated holding and a recorded selection history",
};

export const c0bPartitionLock = {
  schema: "c0b_partition_lock_v1",
  method: "measured from the committed PB1 source-by-instrument matrix",
  first_discovery_date: "2020-01-01",
  market_data_cutoff: "2026-09-30",
  panel_months: 81,
  discovery_blocks: 8,
  regions: [
    { name: "discovery", start: "2020-01-01", end: "2023-12-31", days: 1461, months: 48, panel_months: 48, joint_instruments: { min: 11, median: "58", max: 292 } },
  ],
  coverage_evidence: {
    matrix_path: "reports/pb1/source_by_instrument.json",
    matrix_sha256: "a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165",
    projection_schema: "c0b_partition_evidence_projection_v1",
    evidence_projection_sha256: "f0fdd885",
  },
  unclosed_month_slice: null,
  months: [{ month: "2020-01", jointly_covered: 11, instruments_by_feed: { um_klines: 19, um_funding_rate: 19, um_mark_price_klines: 19 } }],
};

export const c0bMerne = {
  schema: "c0b_merne_v1",
  rule: "MERNE = 2 x the measured discovery-region daily cost drag of the frozen xsmom baseline at 1x (PD46)",
  discovery_region: { first_day: "2020-01-01", last_day: "2023-12-31" },
  drag: {
    days_covered: 1461,
    region_days: 1461,
    first_day: "2020-01-01",
    last_day: "2023-12-31",
    drag_daily: "123/100000",
    drag_daily_decimal: "0.001230000000000000000000000000",
    funding_daily: "1/1000",
    trading_cost_daily: "23/100000",
    definition: "mean(no_cost - net) over the locked window",
  },
  merne_value: "123/50000",
  merne_value_decimal: "0.002460000000000000000000000000",
  exactness: "exact reduced fractions; the decimals are labelled display values",
  inputs: { report_path: "reports/pb5/baselines.json", report_sha256: "6".repeat(64), freeze_path: "reports/pb5/baseline_freeze.json", freeze_sha256: "7".repeat(64), calendar_source: "xsmom eligible_count keys" },
};

/** The repository-relative paths the panels will request for each fixture. */
export const PATHS = {
  gateARecord: "reports/gate_a/gate_a.json",
  wp12Packet: "reports/wp12/packet.json",
  accountPerformance: "reports/runner/account_performance.json",
  runnerPerformance: "reports/runner/performance.json",
  runnerCounts: "reports/runner/counts_and_distributions.json",
  pb2Universe: "reports/pb2/universe.json",
  pb5Baselines: "reports/pb5/baselines.json",
  pb5Freeze: "reports/pb5/baseline_freeze.json",
  gateBRecord: "reports/gate_b/gate_b.json",
  gateCRecord: "reports/gate_c/gate_c.json",
  c0bPartitionLock: "reports/gate_c/c0b/partition_lock.json",
  c0bMerne: "reports/gate_c/c0b/merne.json",
} as const;
