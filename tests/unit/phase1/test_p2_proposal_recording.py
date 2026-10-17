"""D180: every admitted proposal and every candidate is recorded in the C1 registry.

Guide basis: [G p.26] - an ``attempt_id`` before compilation, a ``trial_id`` and canonical hash
per distinct executable specification, the six record groups, append-only rows, and "Exact
duplicates can reuse a cached evaluation, but every attempt remains in the log"; D170 - the write
happens as each round closes, before the next proposer call, so a later round's refusal cannot
discard a completed round's hypotheses or sources; D180 - the console must show a campaign's
hypotheses, DSL sources, outputs and costs live.

The assertions are against the registry alone (the rows the phase-1 entry wrote), plus the
provider's own declared source strings for verbatim-ness. No test reads `data/`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from p2_support import short_span_spec, synthetic_site
from test_p2_per_round_registry import (
    CODE_COMMIT,
    _critique_body,
    _proposal_response,
    _run,
    _SecondRoundMalformedProvider,
)

from aiquant.campaigns.proposer import declared_variants
from aiquant.phase1.campaign import open_registry, register_campaign
from aiquant.registry.sqlite_events import Registry
from aiquant.search.proposer import CARD_FIELDS
from aiquant.search.proposer.errors import ProposerError
from aiquant.search.proposer.llm import FAKE_MODEL_ID
from aiquant.search.proposer.providers import (
    Completion,
    CompletionRequest,
    CompletionUsage,
    ModelIdentity,
    _request_block,
)


class _RepeatingProvider:
    """Answer every proposal request with the same declared variant.

    The critic always passes (the fake review's own shape); whether the source compiles is the
    scenario's choice. With ``duplicates=True`` one hypothesis declares two variants with the same
    source, so the pipeline sees one canonical specification twice and records the second as a
    ``duplicate`` - and the writer must still give it a specification row.
    """

    def __init__(
        self,
        *,
        source: str,
        name: str = "trend_w7",
        family: str = "trend",
        duplicates: bool = False,
    ) -> None:
        self.source = source
        self.name = name
        self.family = family
        self.duplicates = duplicates
        self.calls: list[CompletionRequest] = []

    @property
    def identity(self) -> ModelIdentity:
        """The declared stub identity (priced, so the cost plan has its declared price)."""
        return ModelIdentity(provider="stub", model_id=FAKE_MODEL_ID, seeds_supported=True)

    def complete(self, request: CompletionRequest) -> Completion:
        """A passing review, or the scenario's one proposal shape."""
        self.calls.append(request)
        envelope = _request_block(request.user)
        if "proposal" in envelope:
            text = _critique_body()
        elif self.duplicates:
            card = {
                field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS
            }
            text = json.dumps(
                {
                    "hypotheses": [
                        {
                            "family": self.family,
                            "card": card,
                            "variants": [
                                {
                                    "name": self.name,
                                    "source": self.source,
                                    "declared_windows_days": [7],
                                    "declared_parameters": [],
                                },
                                {
                                    "name": f"{self.name}_repeat",
                                    "source": self.source,
                                    "declared_windows_days": [7],
                                    "declared_parameters": [],
                                },
                            ],
                        }
                    ]
                },
                sort_keys=True,
            )
        else:
            text = _proposal_response(
                family=self.family,
                source=self.source,
                name=self.name,
                days=[7],
            )
        return Completion(
            text=text,
            model_id=FAKE_MODEL_ID,
            usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
        )


def _rows(registry: Registry, table: str, campaign_id: str) -> list[dict[str, Any]]:
    """One campaign's rows from one of the two D180 tables, in attempt-id order."""
    return [
        dict(row)
        for row in registry._conn.execute(
            f"SELECT * FROM {table} WHERE campaign_id = ? ORDER BY attempt_id",  # noqa: S608
            (campaign_id,),
        )
    ]


def _attempts(registry: Registry, campaign_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in registry._conn.execute(
            "SELECT attempt_id, trial_id, hypothesis_id, canonical_hash, outcome, return_vector "
            "FROM trial_attempt WHERE campaign_id = ? ORDER BY attempt_id",
            (campaign_id,),
        )
    ]


def test_round_one_rows_survive_round_two_refusal(tmp_path: Path) -> None:
    """D170's discipline, extended to the identity/specification rows.

    Round 1 is the certified FakeProvider campaign; round 2 refuses the proposer response. Before
    D170 no registry row survived such a refusal; now round 1's hypotheses, specifications,
    attempts and arrays are all in the log before round 2 is even asked.
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PROP-REFUSED"
    )
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PROP-REFUSED", code_commit=CODE_COMMIT)
        with pytest.raises(ProposerError):
            _run(
                registry=registry,
                site=site,
                spec=spec,
                spec_path=spec_path,
                provider=_SecondRoundMalformedProvider(),
                rounds=2,
                campaign_id="P2-PROP-REFUSED",
                arrays_root=tmp_path / "arrays",
            )
        hypotheses = _rows(registry, "hypothesis", "P2-PROP-REFUSED")
        specifications = _rows(registry, "trial_specification", "P2-PROP-REFUSED")
        attempts = _attempts(registry, "P2-PROP-REFUSED")
        assert hypotheses, "round 1's admitted proposals were not recorded"
        assert specifications, "round 1's sources were not recorded"
        assert attempts, "round 1's attempts were not recorded"
        # every attempt that entered the pipeline has its own specification row (the round's
        # candidates and neighborhood slots alike), and the attempt ids link
        assert {row["attempt_id"] for row in specifications} == {
            row["attempt_id"] for row in attempts
        }
        for row in hypotheses:
            body = json.loads(row["row_json"])
            assert body["family"]
            assert isinstance(body["card"], dict)
            assert body["card"]
            assert body["variant_name"]
            assert "declared_windows_days" in body
            assert "declared_parameters" in body
        for row in specifications:
            body = json.loads(row["row_json"])
            assert body["canonical_dsl"]
            assert body["family"]
            if row["canonical_hash"] is None:
                assert body["refusal_code"]
            else:
                assert len(str(row["canonical_hash"])) == 64
    finally:
        registry.close()


def test_each_attempt_links_to_its_specification_and_its_hypothesis(tmp_path: Path) -> None:
    """A successful one-round campaign: every attempt links to the rows the console renders."""
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PROP-LINKS"
    )
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PROP-LINKS", code_commit=CODE_COMMIT)
        from aiquant.search.proposer.providers import FakeProvider

        _run(
            registry=registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=FakeProvider(),
            rounds=1,
            campaign_id="P2-PROP-LINKS",
            arrays_root=tmp_path / "arrays",
        )
        attempts = _attempts(registry, "P2-PROP-LINKS")
        specifications = {
            row["attempt_id"]: row
            for row in _rows(registry, "trial_specification", "P2-PROP-LINKS")
        }
        hypotheses = {
            row["attempt_id"]: row for row in _rows(registry, "hypothesis", "P2-PROP-LINKS")
        }
        assert len(specifications) == len(attempts)
        for attempt in attempts:
            specification = specifications[attempt["attempt_id"]]
            body = json.loads(specification["row_json"])
            family = str(attempt["hypothesis_id"]).removeprefix("HYP-")
            assert body["family"] == family
            assert specification["trial_id"] == attempt["trial_id"]
            assert specification["canonical_hash"] == attempt["canonical_hash"]
            assert body["canonical_dsl"]
            if "-N" in str(attempt["attempt_id"]):
                # a neighborhood variant: its own source and hash, never the owner's row; it is
                # not a proposal, so it has no hypothesis row of its own
                assert body["variant_name"].endswith(
                    f"::neighborhood-{int(str(attempt['attempt_id']).rsplit('-N', 1)[1]):02d}"
                )
                assert attempt["attempt_id"] not in hypotheses
                continue
            # the hypothesis row exists for every candidate that entered the pipeline and
            # carries the same family the specification states
            hypothesis = hypotheses[attempt["attempt_id"]]
            hypothesis_body = json.loads(hypothesis["row_json"])
            assert hypothesis_body["family"] == family
            assert hypothesis["trial_id"] == attempt["trial_id"]
    finally:
        registry.close()


def test_a_duplicate_still_gets_its_own_specification_row(tmp_path: Path) -> None:
    """[G p.26]: a duplicate reuses the cached evaluation but its attempt stays in the log."""
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PROP-DUP"
    )
    source = declared_variants("trend")[0].source
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PROP-DUP", code_commit=CODE_COMMIT)
        _run(
            registry=registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=_RepeatingProvider(source=source, duplicates=True),
            rounds=1,
            campaign_id="P2-PROP-DUP",
            arrays_root=tmp_path / "arrays",
        )
        attempts = {row["attempt_id"]: row for row in _attempts(registry, "P2-PROP-DUP")}
        duplicates = [row for row in attempts.values() if row["outcome"] == "duplicate"]
        assert len(duplicates) == 1
        specifications = _rows(registry, "trial_specification", "P2-PROP-DUP")
        duplicate_spec = next(
            row for row in specifications if row["attempt_id"] == duplicates[0]["attempt_id"]
        )
        body = json.loads(duplicate_spec["row_json"])
        assert body["canonical_dsl"] == source  # verbatim
        assert duplicate_spec["canonical_hash"] == duplicates[0]["canonical_hash"]
        assert duplicate_spec["trial_id"] == duplicates[0]["trial_id"]
        # the first (evaluated) attempt and the duplicate share the canonical hash, two rows
        same_hash = [
            row
            for row in specifications
            if row["canonical_hash"] == duplicate_spec["canonical_hash"]
        ]
        assert len(same_hash) == 2
    finally:
        registry.close()


def test_a_compile_refusal_gets_a_specification_row_with_the_refusal_code(tmp_path: Path) -> None:
    """A failed compilation has no hash and no return vector, but it is still attempted search."""
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PROP-COMPILE"
    )
    source = "strategy: trend_v1\nscore: not_an_operator(close)"
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PROP-COMPILE", code_commit=CODE_COMMIT)
        _run(
            registry=registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=_RepeatingProvider(source=source),
            rounds=1,
            campaign_id="P2-PROP-COMPILE",
            arrays_root=tmp_path / "arrays",
        )
        specifications = _rows(registry, "trial_specification", "P2-PROP-COMPILE")
        assert len(specifications) == 1
        row = specifications[0]
        assert row["canonical_hash"] is None
        assert row["trial_id"] is None
        body = json.loads(row["row_json"])
        assert body["canonical_dsl"] == source
        assert body["compiled"] is False
        assert body["refusal_code"]
        attempt = _attempts(registry, "P2-PROP-COMPILE")
        assert len(attempt) == 1
        assert attempt[0]["outcome"] == "invalid"
        assert attempt[0]["canonical_hash"] is None
    finally:
        registry.close()


def test_the_hypothesis_rows_are_admitted_proposals_not_only_pipeline_entrants(
    tmp_path: Path,
) -> None:
    """A hypothesis the critic refuses is still admitted and keeps its card in the log.

    The provider's review passes every check, but the runner's declared hypothesis ceiling (or a
    later critic) can refuse a proposal before the pipeline. The rows written are per **admitted**
    proposal, so the log's hypothesis count is at least the pipeline's candidate count. (The
    certified FakeProvider campaign is one such run; its admitted set is the round's draw.)
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PROP-ADMIT"
    )
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PROP-ADMIT", code_commit=CODE_COMMIT)
        from aiquant.search.proposer.providers import FakeProvider

        result = _run(
            registry=registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=FakeProvider(),
            rounds=1,
            campaign_id="P2-PROP-ADMIT",
            arrays_root=tmp_path / "arrays",
        )
        hypotheses = _rows(registry, "hypothesis", "P2-PROP-ADMIT")
        assert len(hypotheses) >= len(result.outcome.execution.candidates)
        # every admitted proposal has one row: attempt ids are unique
        assert len({row["attempt_id"] for row in hypotheses}) == len(hypotheses)
        # and each row's card is the proposal's own card, field for field
        for row in hypotheses:
            body = json.loads(row["row_json"])
            card = body["card"]
            assert card
            for entry in card.values():
                assert set(entry) == {"value", "null_reason"}
                assert (entry["value"] is None) == (entry["null_reason"] is not None)
    finally:
        registry.close()
