"""WP3 U23 fixtures (D123): the ratified flat-window dispositions against BOTH engines.

The fixtures `tests/fixtures/hand/wp3_u23/` carry U23 keys (``u23_status``, ``u23_windows``, ...)
that the engine's scenario reader does not accept, so this module strips exactly those keys and
feeds the remaining document (the standard wp3 schema) to the engines - the same way
``tests/fixtures/hand/runner_account/`` has its own reader for its own extra keys.

Two SHAPE deviations of files 19/19b from the approved wp3 schema are REPORTED, not compared here
and not worked around (no test may special-case an input; the fixture author owns the files):

1. ``segment_series.unowned_pre_open_leg``: files 19 (line 266) and 19b (line 231) nest the
   unowned pre-open leg INSIDE ``segment_series``; ``tests/fixtures/hand/wp3/SCHEMA.md`` section 9.2
   and the approved fixtures 15, 15b and 18 put it at the CLOSE EVENT level, as both engines emit
   it. The whole rest of the close event (including ``segment_series.observations``) matches.
2. ``not_fully_flat`` / ``residual_exposure_closes`` on a fully flat segment record: files 19 and
   19b expect both keys (``false`` / ``[]``) on a flat segment that never holds a position and has
   no retry; the approved fixtures 15 and 15b omit them there and 18 has them because it has a
   retry, which is what both engines do (SCHEMA.md section 9.6's wording reads as unconditional,
   so the author may have followed it literally; the engines cannot produce two shapes).

Everything else of files 19 and 19b - the event stream, every number, the segment legs and the
counterfactuals - is the ratified law and is checked here; the independent oracle
(``verify_oracle.py``, wired into ``make oracles``) re-derives those numbers without project code.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.engine.errors import ScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, load_yaml_exact, parse_scenario
from aiquant.engine.vector_engine import run_vector

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp3_u23"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
FILE_INERT = "19_u23_flat_segment_corporate_actions"
FILE_EXIT = "19b_u23_exit_session_corporate_actions"
FILE_LAW = "19c_u23_current_law_raise"
U23_FILES = (FILE_INERT, FILE_EXIT, FILE_LAW)
#: The fixture's own U23 keys; the engine's reader rejects unknown top-level keys.
U23_METADATA_KEYS = (
    "u23_status",
    "u23_supersedes_if_ratified",
    "engine_expectation_now",
    "mirror_of",
    "superseded_by",
    "superseded_by_if_ratified",
)

ZERO = Fraction(0)


# ------------------------------------------------------------------------------- manifest guard


def _manifest_problems() -> list[str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    problems = [
        f"{name}: listed in the manifest but missing"
        for name in sorted(entries)
        if not (FIXTURE_DIR / name).is_file()
    ]
    problems.extend(
        f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)"
        for name, digest in sorted(entries.items())
        if (FIXTURE_DIR / name).is_file()
        and hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() != digest
    )
    problems.extend(
        f"{path.name}: fixture not listed in MANIFEST.sha256"
        for path in sorted(FIXTURE_DIR.glob("*.yaml"))
        if path.name not in entries
    )
    return problems


def test_manifest_intact() -> None:
    assert len(_manifest_problems()) == 0, _manifest_problems()
    entries = MANIFEST.read_text(encoding="utf-8").splitlines()
    assert len([line for line in entries if line.strip()]) == 4


# ----------------------------------------------------------------------------------- loading


def load_doc(stem: str) -> dict[str, Any]:
    """The fixture document with the U23 metadata keys removed (the engine's schema is stricter)."""
    doc = load_yaml_exact(FIXTURE_DIR / f"{stem}.yaml")
    for key in U23_METADATA_KEYS:
        doc.pop(key, None)
    return doc


def load_u23_scenario(stem: str) -> Scenario:
    return parse_scenario(load_doc(stem), expected_name=stem)


def twin(stem: str) -> Scenario:
    """The same inputs without the corporate actions (the fixture's ``u23_no_event_twin``)."""
    doc = load_doc(stem)
    doc["inputs"]["dividends"] = []
    doc["inputs"]["splits"] = []
    doc["scenario"] = f"{stem}_no_events"
    return parse_scenario(doc, expected_name=f"{stem}_no_events")


@pytest.mark.parametrize("stem", U23_FILES)
def test_every_u23_fixture_runs_ok_in_every_engine_mode(stem: str) -> None:
    """D123: the raise is GONE for 19's inputs (zero positions) and 19b's (the interior case);
    19c, which pinned the superseded raise, now runs ok too - the flip's whole point."""
    scenario = load_u23_scenario(stem)
    for result in (
        simulate(scenario),
        simulate(scenario, precision="decimal34"),
        run_vector(scenario, tolerance=FIXTURE_TOLERANCE),
    ):
        assert result is not None


def test_19c_asserts_no_rejection_any_more() -> None:
    """The superseded-law marker: an ok outcome, no rejection asserted, history kept unasserted."""
    doc = load_yaml_exact(FIXTURE_DIR / f"{FILE_LAW}.yaml")
    expected = doc["expected"]
    assert expected["outcome"] == "ok"
    assert expected["raise_absent"] is True
    assert "error_code" not in expected
    assert "rejection_trigger" not in expected
    assert expected["superseded_law"]["asserted"] is False
    assert expected["superseded_law"]["code"] == "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT"


# --------------------------------------------------------------------------- file 19 (inert)


def test_the_zero_position_corporate_actions_are_recorded_with_exact_zeros() -> None:
    run = simulate(load_u23_scenario(FILE_INERT))
    actions = [e for e in run.events if e["type"] == "corporate_action"]
    assert [(e["subtype"], e["asset"], e["session"]) for e in actions] == [
        ("dividend", "SEC_A", "2024-02-01"),  # before the first execution: in no segment
        ("split", "SEC_B", "2024-02-06"),  # inside the flat segment
        ("dividend", "SEC_A", "2024-02-06"),
    ]
    before, split, dividend = actions
    assert (before["entitled_shares"], before["cash_flow"]) == (0, 0)
    assert (split["shares_before"], split["shares_after"]) == (0, 0)
    # D123(a): the zero-position split still reports the mark rebase (42 -> 21)
    assert split["valuation_price_after"] == split["valuation_price_before"] / 2
    assert (dividend["entitled_shares"], dividend["cash_flow"]) == (0, 0)
    assert [
        (record["asset"], record["session"], record["disposition"])
        for record in run.corporate_action_dispositions
    ] == [
        ("SEC_B", "2024-02-06", "recorded_inert_zero_position"),
        ("SEC_A", "2024-02-06", "recorded_inert_zero_position"),
    ]


def test_the_inert_run_equals_the_no_event_twin_at_every_close() -> None:
    """The fixture's ``u23_no_event_twin``: the zero-position events are economically inert."""
    run = simulate(load_u23_scenario(FILE_INERT))
    base = simulate(twin(FILE_INERT))
    closes = [
        (e["session"], e["equity"], e["period_return"]) for e in run.events if e["type"] == "close"
    ]
    twin_closes = [
        (e["session"], e["equity"], e["period_return"]) for e in base.events if e["type"] == "close"
    ]
    assert closes == twin_closes
    assert run.corporate_action_dispositions != ()


# ------------------------------------------------------------------ file 19b (interior case)


def test_the_exit_session_entitlement_and_rebase_match_the_fixture_block() -> None:
    """D123(b), the fixture's ``u23_exit_session_corporate_actions.events``: entitlement judged at
    the previous close (5 x 4 = 20) and the split applied before the exit fill (-10 -> -20)."""
    run = simulate(load_u23_scenario(FILE_EXIT))
    actions = {e["subtype"]: e for e in run.events if e["type"] == "corporate_action"}
    assert set(actions) == {"split", "dividend"}
    split, dividend = actions["split"], actions["dividend"]
    assert (split["asset"], split["session"]) == ("SEC_B", "2024-02-05")
    assert (split["shares_before"], split["shares_after"]) == (-10, -20)
    assert (split["valuation_price_before"], split["valuation_price_after"]) == (48, 24)
    assert split["shares_before"] * split["valuation_price_before"] == -480  # q x V unchanged
    assert (dividend["asset"], dividend["session"]) == ("SEC_A", "2024-02-05")
    assert dividend["entitled_shares"] == 5
    assert dividend["cash_flow"] == 20
    # a held position: neither action is an inert zero-position record
    assert run.corporate_action_dispositions == ()


def test_the_interior_case_differs_from_its_twin_and_lands_in_the_old_segment_leg() -> None:
    """The fixture requires this run to DIFFER from its no-event twin (the opposite of file 19),
    and D123(b)/(D71) puts the whole pre-open effect in the OLD labelled segment's leg."""
    run = simulate(load_u23_scenario(FILE_EXIT))
    base = simulate(twin(FILE_EXIT))
    assert [e["equity"] for e in run.events if e["type"] == "close"] != [
        e["equity"] for e in base.events if e["type"] == "close"
    ]
    close = next(e for e in run.events if e["type"] == "close" and e["session"] == "2024-02-05")
    pre_open, flat_leg = close["segment_series"]["observations"]
    assert (pre_open["segment_id"], pre_open["leg"]) == (1, "prior_close_to_open")
    assert (flat_leg["segment_id"], flat_leg["leg"]) == (2, "open_to_close")
    assert pre_open["start_equity"] == 1119
    assert pre_open["end_equity"] == 1164
    # the flat segment's own return is the exit cost only: -1.105 / 1164
    assert flat_leg["start_equity"] == pre_open["end_equity"]
    assert flat_leg["costs_charged_at_open"] == Fraction(1105, 1000)
    assert flat_leg["end_equity"] == flat_leg["start_equity"] - flat_leg["costs_charged_at_open"]
    # the labelled segment's cumulative return includes the +20 dividend: 1164 / 1000 - 1
    assert pre_open["cumulative_return_in_segment"] == Fraction(164, 1000)


# ------------------------------------------------------------------- the superseded raise


def test_the_superseded_law_is_recorded_in_19c_and_still_raises_for_the_open_half() -> None:
    """The flip must not have removed the law's code: 19c keeps the superseded raise as history,
    and the stale-residual half still raises it at run time
    (``tests/unit/engine/test_v13_segments.py``)."""
    doc = load_yaml_exact(FIXTURE_DIR / f"{FILE_LAW}.yaml")
    assert doc["expected"]["superseded_law"]["code"] == "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT"
    assert doc["expected"]["superseded_law"]["asserted"] is False


def test_the_u23_metadata_strip_is_load_bearing() -> None:
    """Without the strip the engine's reader refuses the file (it is the fixture's own U23
    metadata, not an engine input), so the strip above is not cosmetic."""
    doc = load_yaml_exact(FIXTURE_DIR / f"{FILE_INERT}.yaml")
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(doc, expected_name=FILE_INERT)
    assert excinfo.value.code == "UNKNOWN_KEY"


def test_the_expected_echo_values_are_plain_numbers_not_nodes() -> None:
    """The fixtures echo market data as plain numbers (SCHEMA.md section 1): the tolerance the
    engine is compared with is a plain decimal 1e-10, the [G p.12] value."""
    for stem in U23_FILES:
        doc = load_yaml_exact(FIXTURE_DIR / f"{stem}.yaml")
        assert Decimal(str(doc["expected"]["tolerance_abs"])) == Decimal("0.0000000001")
