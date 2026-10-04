"""Golden hash pin of ``make fixtures`` (plan WP3: "output hashes are stable", [G p.33]).

``python -m aiquant.engine.fixture_report`` prints one SHA-256 per fixture (of the exact event log)
and an OVERALL hash over ``name:hash:labels=<labels>`` lines. This test pins both. If either
changes, the accounting output of some fixture changed: that is a decision, not a refactor. Update
the pin ONLY together with a documented reason (conventions amendment, decision log entry) and
state the old and new OVERALL in the commit message.

History of the pinned OVERALL:

* v1 (conventions C01-C22, 15 fixtures, labels not part of the hash):
  ``c1191d12efd3053aeb328cfd3b2f9080d173bc9ffbc60e5f2f8a855a59518f2a``.
* v1.1 (this pin; conventions C17 label rule D19 and C23 D18): ``4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71``.
  Why it changed although no event byte of fixtures 01-12 changed (their per-fixture hashes are
  identical to v1, and the v1 OVERALL is reproduced from them): (1) the overall hash now also covers
  each result's labels, which v1.1 makes engine-computed and per-run (05b, 08, 09, 10, 11 carry
  ``cost_scenario``; 09 and 10 also their portfolio label); (2) three fixtures were added: 11b (same
  events as 11, declared provenance, no label), and 14 and 14b (rejected ``TERMINATED_WITHOUT_EVENT``
  at run time and at load).
"""

# ruff: noqa: E501  (the pinned values are 64-hex-digit hashes)
from __future__ import annotations

from pathlib import Path

from aiquant.engine import fixture_report

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3"

GOLDEN_OVERALL = "4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71"

#: Per-fixture event-log hash, or ``REJECTED <code>``.
GOLDEN_FIXTURES = {
    "01_cash_only": "c9735d0921bf1e91ce0d9f34551de33ba77483bf052988106762b90d00c9d092",
    "02_one_asset": "a471f3ca318f6f9adb0708cf4916d6907e720706857a89e007a4e7cd9eb9b71f",
    "03_two_assets_rebalance": "9e3d0d203df1216c51787a0bf3939a79053fd856f2ed6853f4e7d31b0e620b58",
    "04_split": "797936e5c8e7879af9b34a089ba6475f3bea5e84281f8c4fa2704901cf46844d",
    "05_cash_dividend": "03887491e4f8e7576fa4c30aa7f335908b07bb433c71078ca435e199b115cad4",
    "05b_short_dividend_debit": "3d5713feb2d7d58ef752a17a49520c7b2336028d2bb1c3726770c26db6816b6a",
    "06_missing_quote": "c150ad8b0ac3d005dfced9d3eed37a7d9c6b7084db80d30f001aada7fceaf11c",
    "07_terminal_event": "749e5d5505d23e61d1865706a9cc38456c14aac79455c5379c65b0bf32b0b374",
    "07b_terminal_event_unresolved": "2287aaffce1bb7f34bbb540156a34d275b6c7a92f2020add81a728e95d132504",
    "08_drifted_weight_rebalance": "05f60c6fc267adc22a42ed0adaeb91b8f01b11430fccf11edd58e34afc53f915",
    "09_funded_long_short": "84c118dc44432c6640bfe9370dc0bebb9c6ae1469485c48384698ed84e7a4660",
    "10_economic_spread": "5f42cf2932e8e11e411b2b1e5e500ecaf9a9bac48956cba1518341f358eee72f",
    "11_short_borrow_cost_scenario": "f2a4c967dd3b2f8dfd45929f63fee7f8fbcccd3df6640c8952c829206de522c9",
    "11b_short_with_borrow_provenance": "f2a4c967dd3b2f8dfd45929f63fee7f8fbcccd3df6640c8952c829206de522c9",
    "12_unfilled_trade": "c5fe83f734fb69eb97c8315b7657ce896ba2abfac24aa40ac5f1d627cdbf6646",
    "13_double_counted_dividend_trap": "REJECTED DOUBLE_COUNTED_DIVIDEND",
    "14_terminated_quote_without_event": "REJECTED TERMINATED_WITHOUT_EVENT",
    "14b_terminated_quote_targeted_without_event": "REJECTED TERMINATED_WITHOUT_EVENT",
}


def test_fixture_report_matches_the_pinned_golden_hashes() -> None:
    lines, problems = fixture_report.run(FIXTURE_DIR)
    assert problems == []
    per_fixture = dict(line.split("  ", 1) for line in lines if not line.startswith("OVERALL"))
    overall = next(line.split("  ", 1)[1] for line in lines if line.startswith("OVERALL"))
    assert per_fixture == GOLDEN_FIXTURES, (
        "a fixture's accounting output changed; if intended, update GOLDEN_FIXTURES with the "
        "reason in the decision log"
    )
    assert overall == GOLDEN_OVERALL, (
        f"OVERALL changed to {overall}; update GOLDEN_OVERALL only with a documented reason"
    )


def test_the_golden_overall_is_reproduced_by_a_second_run() -> None:
    first = fixture_report.run(FIXTURE_DIR)
    second = fixture_report.run(FIXTURE_DIR)
    assert first == second
