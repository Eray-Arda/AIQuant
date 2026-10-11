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
* v1.3 (conventions C24-C28, decisions D69, D71-D74; fixtures 15, 15b, 16a-16c, 17, 18 added to the
  directory): ``fixture_report`` now prints two overall lines. ``OVERALL_LEGACY18`` is the v1.1
  pin above, recomputed over the ORIGINAL 18 names only: it must not move (the old fixtures'
  event hashes and labels are unchanged, and the old pin test below is kept as it was).
  ``OVERALL`` covers the whole directory (25 fixtures) and is the new full-set pin
  ``ffae7c380084a3ce35f0d36ab8a16f4d76cc94c95c1dc1560c2e6f3d8c895724``; it differs from the v1.1
  value only because of the 7 added fixtures. A segmented run is hashed with its segment report;
  fixture 17 (no segment key) hashes exactly like fixture 09.
* v1.4 (fixture 19 added, U5 resolved by controller decision D112): ``OVERALL_LEGACY18`` is still
  ``4de5e9b0...`` and every per-fixture hash of the 25 older fixtures is unchanged. The full-set
  ``OVERALL`` (26 fixtures) moved from ``ffae7c38...`` to ``3a4e44d0edc799c67260301e874097c249e1489fabd104ea14d88251025b5c8e``
  only because fixture 19 joined the directory; fixture 19's own pin is
  ``6c96dd0752e891410777fc7d46b19a7053c7a5f7a73caa6a68794335c1301aec`` (split applied first,
  dividend paid per post-split share on the post-split count).
"""

# ruff: noqa: E501  (the pinned values are 64-hex-digit hashes)
from __future__ import annotations

from pathlib import Path

from aiquant.engine import fixture_report

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3"

#: v1.1 pin, now computed over the original 18 fixtures only (``OVERALL_LEGACY18``).
GOLDEN_OVERALL = "4de5e9b0e8b8375370baf841ccb514392562f2654e532c7aeaee398d50522c71"
#: v1.4 pin over the whole directory (26 fixtures; fixture 19 added, U5/D112). The v1.3 full-set
#: value ``ffae7c38...`` is superseded and kept in the module docstring history.
GOLDEN_OVERALL_FULL = "3a4e44d0edc799c67260301e874097c249e1489fabd104ea14d88251025b5c8e"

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


#: v1.3 fixtures (segment tags, D69): per-fixture hash (events plus segment report) or rejection.
GOLDEN_V13_FIXTURES = {
    "15_segment_flat_unavailable": "b37eab58afac5e6194f66175e85cf60db241e38ac0b8e8ae3e34571b0face107",
    "15b_segment_spread_borrow_flat": "79e5290a9482600fabe861e926c71bfd4fd7a718dec1206218872f899d56c703",
    "16a_reject_labelled_segment_net_nonzero": "REJECTED PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    "16b_reject_flat_segment_nonzero_target": "REJECTED FLAT_SEGMENT_NONZERO_TARGET",
    "16c_reject_flat_segment_carries_label": "REJECTED FLAT_SEGMENT_CARRIES_LABEL",
    # fixture 17 is the regression of 09: identical inputs, identical output, identical hash
    "17_regression_unsegmented_reuses_09": GOLDEN_FIXTURES["09_funded_long_short"],
    "18_segment_flat_exit_unfilled": "0ee9a15706c1d224c13daf6731cb9d4a8f2d741b89beacbc9e9b0bf9c368e640",
}

#: v1.4 fixtures (U5 resolved by D112): fixture 19's per-fixture hash; the LEGACY-18 and v1.3
#: per-fixture hashes are unchanged.
GOLDEN_V14_FIXTURES = {
    "19_same_day_split_and_dividend": "6c96dd0752e891410777fc7d46b19a7053c7a5f7a73caa6a68794335c1301aec",
}


def _split(lines: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    per_fixture = dict(line.split("  ", 1) for line in lines if not line.startswith("OVERALL"))
    overall = dict(line.split("  ", 1) for line in lines if line.startswith("OVERALL"))
    return per_fixture, overall


def test_fixture_report_matches_the_pinned_golden_hashes() -> None:
    """The v1.1 pin kept for the ORIGINAL 18 fixtures: the old hashes and the old OVERALL."""
    lines, problems = fixture_report.run(FIXTURE_DIR)
    assert problems == []
    per_fixture, overall = _split(lines)
    old_hashes = {name: per_fixture[name] for name in fixture_report.LEGACY_FIXTURES}
    assert old_hashes == GOLDEN_FIXTURES, (
        "a fixture's accounting output changed; if intended, update GOLDEN_FIXTURES with the "
        "reason in the decision log"
    )
    assert set(GOLDEN_FIXTURES) == set(fixture_report.LEGACY_FIXTURES)
    assert overall["OVERALL_LEGACY18"] == GOLDEN_OVERALL, (
        f"OVERALL_LEGACY18 changed to {overall['OVERALL_LEGACY18']}; the original 18 fixtures "
        "must not move (D69)"
    )


def test_fixture_report_matches_the_full_set_pin() -> None:
    """The v1.4 pin: every per-fixture hash of the whole directory and its OVERALL."""
    lines, problems = fixture_report.run(FIXTURE_DIR)
    assert problems == []
    per_fixture, overall = _split(lines)
    assert per_fixture == {**GOLDEN_FIXTURES, **GOLDEN_V13_FIXTURES, **GOLDEN_V14_FIXTURES}
    assert overall["OVERALL"] == GOLDEN_OVERALL_FULL, (
        f"OVERALL changed to {overall['OVERALL']}; update GOLDEN_OVERALL_FULL only with a "
        "documented reason"
    )


def test_the_golden_overall_is_reproduced_by_a_second_run() -> None:
    first = fixture_report.run(FIXTURE_DIR)
    second = fixture_report.run(FIXTURE_DIR)
    assert first == second
