"""The ``--dry-run`` CLI: one propose -> critique cycle on the fixture-scale world, offline.

[G p.32]: "Null testing needs the actual search skeleton, so implement a minimal proposer/compiler
loop before null certification, **without exposing it to real discovery performance**." The dry run
is that loop for the Phase-1 roles: it builds the prompt, gets a (fake) response, parses it, reviews
it, records the fields and publishes the cost line - with no campaign, no real crypto data and no
network call.

The refusal paths are asserted too, because they are the point of shipping a dry run at all: a live
provider needs the explicit ``--allow-live-call`` *and* its key; the command refuses a DRAFT spec
exactly like a campaign does; and no run writes a file into the repository.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from c0b_support import draft_spec_text
from proposer_support import REPO, frozen_spec_file

from aiquant.search.dsl import load_limits
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer.cli import EXIT_OK, EXIT_REFUSED, build_parser, main, run_dry_run

RECORD_LINE = re.compile(
    r"^record \(the C6 campaign record's live fields\): prompt_hash=(?P<hash>\S+) "
    r"prompt_hash_reason=(?P<reason>\S+) critic_version=(?P<version>\S+)$",
    re.MULTILINE,
)


def dry_run_args(spec: Path, out_dir: Path, *extra: str) -> list[str]:
    """The declared dry-run command line (one place, so every test runs the same shape)."""
    return [
        "--dry-run",
        "--provider",
        "fake",
        "--spec",
        str(spec),
        "--out-dir",
        str(out_dir),
        "--seed",
        "20261012",
        *extra,
    ]


def test_the_dry_run_prints_the_request_the_response_the_records_and_the_cost(
    tmp_path: Path, capsys: object
) -> None:
    """One cycle, printed in full: request, response, recorded fields, cost line, runtime row."""
    spec = frozen_spec_file(tmp_path)
    out_dir = tmp_path / "world"
    code = main(dry_run_args(spec, out_dir))
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code == EXIT_OK
    out = captured.out
    assert "dry_run: provider=fake model=fake-deterministic-v1 seed=20261012" in out
    assert "no real discovery performance is viewed" in out
    assert "status=FROZEN_v4" in out
    assert "world: W-ZE design=zero_edge" in out
    request_line = next(line for line in out.splitlines() if line.startswith("request: "))
    block = json.loads(request_line.removeprefix("request: "))
    assert block["campaign"]["campaign_id"] == "P1-DRY-RUN-0001"
    assert block["limits"]["max_hypotheses"] == 20
    assert block["feedback"]["validation_feedback_to_proposer"] == "forbidden"
    # prompt schema v2: the request publishes the input vocabularies (the field set the pipeline's
    # availability check accepts and the window grid the compiler enforces).
    assert block["schema_version"] == "p1-proposal-request-v2"
    assert block["available_inputs"]["readable_fields"] == list(PANEL_FIELDS)
    assert block["available_inputs"]["window_grid_days"] == list(
        load_limits(REPO / "specs" / "search_spec.yaml").window_grid_days
    )
    assert "response (the provider's own text):" in out
    assert '"hypotheses"' in out, "the provider's own text is printed"
    assert "proposals: 12 from 4 families" in out
    assert "card_filled=7/7" in out, "the Phase-1 card fields are non-null"
    assert "critique (recorded evidence" in out
    record = RECORD_LINE.search(out)
    assert record is not None, "the record line is printed"
    assert len(record.group("hash")) == 64
    assert record.group("reason") == "None"
    assert record.group("version") == "llm-p1-critic-v2"
    assert "cost line: model_cost_per_campaign=" in out
    assert "USD (proposer=" in out
    assert "runtime row: field=model_cost_per_campaign value=" in out
    cost_row = next(line for line in out.splitlines() if line.startswith("runtime row: "))
    assert "reason=None" in cost_row
    assert "unit=currency" in cost_row
    assert "proposer: " in out
    assert "critic: " in out


def test_the_dry_run_is_deterministic(tmp_path: Path, capsys: object) -> None:
    """Two runs on identical inputs print identical bytes (the recorded hash included)."""
    spec = frozen_spec_file(tmp_path)
    first_code = main(dry_run_args(spec, tmp_path / "world"))
    first = capsys.readouterr().out  # type: ignore[attr-defined]
    second_code = main(dry_run_args(spec, tmp_path / "world"))
    second = capsys.readouterr().out  # type: ignore[attr-defined]
    assert (first_code, second_code) == (EXIT_OK, EXIT_OK)
    assert first == second


def test_the_dry_run_writes_no_file_into_the_repository(tmp_path: Path, capsys: object) -> None:
    """A dry run builds the site's declared grid and never writes the world to disk."""
    spec = frozen_spec_file(tmp_path)
    out_dir = tmp_path / "unwritten"
    assert main(dry_run_args(spec, out_dir)) == EXIT_OK
    capsys.readouterr()  # type: ignore[attr-defined]
    written = [path for path in out_dir.rglob("*") if path.is_file()] if out_dir.exists() else []
    assert written == []
    assert not (REPO / "reports" / "phase1_dry_run").exists()


def test_a_live_provider_needs_the_explicit_flag_and_its_key(
    tmp_path: Path, capsys: object, monkeypatch: object
) -> None:
    """No live call happens by default, and without a key the refusal precedes any transport.

    The keys are removed from the environment for the duration of the test, so the assertion holds
    whether or not the operator runs the suite from a shell that exports them: **the suite runs with
    no keys present**.
    """
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)  # type: ignore[attr-defined]
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)  # type: ignore[attr-defined]
    spec = frozen_spec_file(tmp_path)
    code = main(dry_run_args(spec, tmp_path / "world", "--provider", "openai"))
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code == EXIT_REFUSED
    assert "REFUSED" in captured.err
    assert "DRY_RUN_LIVE_PROVIDER_REFUSED" in captured.err
    assert captured.out == ""
    # with the flag but no key in the environment: refused by name, never attempted
    code = main(
        dry_run_args(spec, tmp_path / "world", "--provider", "deepseek", "--allow-live-call")
    )
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code == EXIT_REFUSED
    assert "DEEPSEEK_API_KEY" in captured.err
    assert "PROVIDER_KEY_MISSING" in captured.err


def test_the_cli_refuses_without_the_dry_run_flag_and_on_a_draft_spec(
    tmp_path: Path, capsys: object
) -> None:
    """The two entry boundaries: the flag is required; a DRAFT spec is refused, a frozen one is not.

    Since C5's re-issues the real ``specs/search_spec.yaml`` is frozen (today FROZEN_v4) and the
    CLI accepts it; the DRAFT refusal is exercised on the recorded pre-flip DRAFT text
    (``c0b_support``), which is that same spec before the flip.
    """
    spec = frozen_spec_file(tmp_path)
    without_flag = [arg for arg in dry_run_args(spec, tmp_path / "world") if arg != "--dry-run"]
    assert main(without_flag) == EXIT_REFUSED
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "pass --dry-run" in captured.err

    draft = tmp_path / "search_spec_draft_v1.yaml"
    draft.write_text(draft_spec_text(), encoding="utf-8")
    assert main(dry_run_args(draft, tmp_path / "world")) == EXIT_REFUSED
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "REFUSED" in captured.err
    assert "FROZEN" in captured.err.upper()

    # the committed spec is frozen: the same command line runs the cycle and prints its status
    real = REPO / "specs" / "search_spec.yaml"
    assert main(dry_run_args(real, tmp_path / "world")) == EXIT_OK
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "status=FROZEN_v4" in captured.out
    assert not (tmp_path / "world" / "search_spec.yaml").exists()


def test_the_dry_runs_reviews_carry_the_vocabularies_the_request_declares(
    tmp_path: Path, monkeypatch: object
) -> None:
    """The section-5 smoke path sends the declared set to the reviewer, exactly as a campaign does.

    The smoke procedure runs this CLI with a live provider, so the v2 fix must be live here too:
    each critique request has to carry the same `available_inputs` the proposer's request publishes
    - otherwise the smoke's `dependent_on_unavailable_inputs` verdicts would be judged against
    nothing, which is the half of the shipped defect this path was blind to.
    """
    from aiquant.search.proposer import cli as cli_module
    from aiquant.search.proposer.critic import CRITIQUE_SCHEMA_VERSION
    from aiquant.search.proposer.prompt import REQUEST_CLOSE, REQUEST_OPEN
    from aiquant.search.proposer.providers import FakeProvider

    provider = FakeProvider()
    monkeypatch.setattr(cli_module, "build_provider", lambda *args, **kwargs: provider)  # type: ignore[attr-defined]
    spec = frozen_spec_file(tmp_path)
    args = build_parser().parse_args(dry_run_args(spec, tmp_path / "world"))
    assert run_dry_run(args, out=io.StringIO()) == EXIT_OK
    critiques = [call for call in provider.calls if CRITIQUE_SCHEMA_VERSION in call.user]
    assert critiques, "the dry run reviews the proposals it drew"
    limits = load_limits(spec)
    for call in critiques:
        start = call.user.index(REQUEST_OPEN) + len(REQUEST_OPEN)
        block = json.loads(call.user[start : call.user.index(REQUEST_CLOSE)])
        assert block["available_inputs"] == {
            "readable_fields": list(PANEL_FIELDS),
            "window_grid_days": list(limits.window_grid_days),
        }
        assert "The request declares its available-input vocabulary" in call.user
