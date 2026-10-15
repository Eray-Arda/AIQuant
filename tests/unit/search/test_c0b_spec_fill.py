"""C0b spec filling: byte preservation, the enumerated set, determinism and the refusals.

Covers ``specs/c0b_design.md`` C0b-12: the flip rewrites exactly the enumerated leaves' bodies and
appends the four reserved ``seeds`` leaves, changing no other byte of ``specs/search_spec.yaml``.
Every test runs on the real spec **text** in memory (read-only) or on ``tmp_path`` copies; nothing
here writes the real spec.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from c0b_support import (
    REAL_SPEC,
    SYNTH_REQUEST,
    draft_spec_text,
    matrix_document,
    panel_rows,
    real_spec_text,
    write_matrix,
)

from aiquant.search.partition import measure_partition_lock
from aiquant.search.spec import (
    FROZEN_STATUS,
    SearchSpecError,
    iter_parameters,
    load_search_spec,
    parse_search_spec,
    require_frozen,
)
from aiquant.search.spec_fill import (
    LeafFill,
    SpecFillError,
    apply_fills,
    leaf_bodies,
    leaf_paths,
    leaf_spans,
)

#: The enumerated fill set of the C0b flip (design C0b-12), with synthetic phase-1 values.
ENUMERATED_PATHS: tuple[str, ...] = (
    "metadata.status",
    "metadata.c0a_draft_scope",
    "partition.first_discovery_date",
    "partition.market_data_cutoff",
    "partition.coverage_digest",
    "merne.measured_daily_cost_drag",
    "merne.merne_value",
    "seeds.certification_draw_procedure",
    "seeds.certification_manifest_id",
    "seeds.certification_manifest_frozen_at",
    "seeds.certification_manifest_sha256",
    "unresolved.c0b_measured_blocks",
)
INSERTED_PATHS: tuple[str, ...] = (
    "seeds.certification_draw_procedure",
    "seeds.certification_manifest_id",
    "seeds.certification_manifest_frozen_at",
    "seeds.certification_manifest_sha256",
)
CHAIN_ANCHORS: tuple[str, ...] = (
    "seeds",
    "seeds.certification_draw_procedure",
    "seeds.certification_manifest_id",
    "seeds.certification_manifest_frozen_at",
)


def synthetic_fills() -> tuple[LeafFill, ...]:
    """The enumerated set with declared synthetic values (the phase-1 rehearsal of the flip)."""
    return (
        LeafFill(
            path="metadata.status",
            value=FROZEN_STATUS,
            source="[G p.3, 35]; docs/plan_phase0c.md C0",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="metadata.c0a_draft_scope",
            value="synthetic_completion",
            source="[G p.21, 35]; docs/plan_phase0c.md C0",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="partition.first_discovery_date",
            value="2020-01-01",
            source="[G p.21]; PD30",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="partition.market_data_cutoff",
            value="2026-09-30",
            source="[G p.21]; PD30",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="partition.coverage_digest",
            value="a" * 64,
            source="[G p.13, 21]; PD30",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="merne.measured_daily_cost_drag",
            value="1/1000",
            source="PD46 (frozen by the controller 2026-10-11, user review pending)",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path="merne.merne_value",
            value="1/500",
            source="PD46 (frozen by the controller 2026-10-11, user review pending)",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
        LeafFill(
            path=INSERTED_PATHS[0],
            value="synthetic draw procedure",
            source="C6-A3; PD39",
            note="synthetic phase-1 rehearsal (tests only)",
            insert_after=CHAIN_ANCHORS[0],
        ),
        LeafFill(
            path=INSERTED_PATHS[1],
            value="SEED-SYNTH-0001",
            source="C6-R13; PD39",
            note="synthetic phase-1 rehearsal (tests only)",
            insert_after=CHAIN_ANCHORS[1],
        ),
        LeafFill(
            path=INSERTED_PATHS[2],
            value="2026-01-01T00:00:00Z",
            source="C6-R13; PD39",
            note="synthetic phase-1 rehearsal (tests only)",
            insert_after=CHAIN_ANCHORS[2],
        ),
        LeafFill(
            path=INSERTED_PATHS[3],
            value="b" * 64,
            source="C6-R13; PD39",
            note="synthetic phase-1 rehearsal (tests only)",
            insert_after=CHAIN_ANCHORS[3],
        ),
        LeafFill(
            path="unresolved.c0b_measured_blocks",
            value="c0b_complete_synthetic",
            source="docs/plan_phase0c.md C0; [G p.21, 35]",
            note="synthetic phase-1 rehearsal (tests only)",
        ),
    )


# ------------------------------------------------------------------ the scanner vs the loader
def test_the_scanner_agrees_with_the_real_loader() -> None:
    """The scanner's leaf set equals the loader's on both committed texts (203 -> 207 leaves)."""
    for text, expected in ((draft_spec_text(), 203), (real_spec_text(), 207)):
        spec = parse_search_spec(text)
        loaded = {path for path, _ in iter_parameters(spec.tree)}
        scanned = set(leaf_paths(text))
        assert scanned == loaded
        assert len(scanned) == len(loaded) == expected
    # the flip added exactly the four seeds leaves
    added = set(leaf_paths(real_spec_text())) - set(leaf_paths(draft_spec_text()))
    assert added == set(INSERTED_PATHS)


def test_leaf_bodies_cover_every_leaf() -> None:
    text = draft_spec_text()
    bodies = leaf_bodies(text)
    assert set(bodies) == set(leaf_paths(text))
    assert all(body for body in bodies.values())


# ------------------------------------------------------------------------ byte preservation
def test_every_other_leaf_is_byte_identical_and_the_result_loads_frozen() -> None:
    before = draft_spec_text()
    fills = synthetic_fills()
    after = apply_fills(before, fills)

    # (1) leaf-level: every non-filled leaf keeps its body lines verbatim
    before_bodies = leaf_bodies(before)
    after_bodies = leaf_bodies(after)
    filled = {fill.path for fill in fills}
    for path, body in before_bodies.items():
        if path in filled:
            continue
        assert after_bodies[path] == body, path

    # (2) line-level: outside every filled/inserted leaf's range the two texts are line-for-line
    #     identical (the only added blanks are the declared block separators)
    before_lines = before.split("\n")
    after_lines = after.split("\n")
    before_spans = leaf_spans(before)
    after_spans = leaf_spans(after)
    before_touched = {
        index for path in filled if path in before_spans for index in range(*before_spans[path])
    }
    touched_paths = frozenset(filled) | frozenset(INSERTED_PATHS)
    after_touched = {index for path in touched_paths for index in range(*after_spans[path])}
    before_outside = [
        line for index, line in enumerate(before_lines) if index not in before_touched
    ]
    after_outside = [line for index, line in enumerate(after_lines) if index not in after_touched]
    assert [line for line in after_outside if line.strip()] == [
        line for line in before_outside if line.strip()
    ]
    assert after_outside.count("") == before_outside.count("") + len(INSERTED_PATHS)

    # (2b) each filled leaf's body is exactly the rendered block (the byte format is pinned here,
    #      independently of the writer's own renderer)
    import json as _json

    for fill in fills:
        body = (
            f"    value: {_json.dumps(fill.value)}",
            f"    source: {_json.dumps(fill.source)}",
            f"    note: {_json.dumps(fill.note)}",
        )
        assert after_bodies[fill.path] == body, fill.path

    # (3) order: the pre-existing leaf sequence survives, the inserted leaves follow in order
    before_paths = leaf_paths(before)
    after_paths = leaf_paths(after)
    assert [path for path in after_paths if path in set(before_paths)] == list(before_paths)
    assert [path for path in after_paths if path not in set(before_paths)] == list(INSERTED_PATHS)

    # (4) the loader accepts the filled text as FROZEN_v1 and the new leaves carry their values
    spec = parse_search_spec(after)
    require_frozen(spec)
    assert spec.value("metadata.status") == FROZEN_STATUS
    for path in INSERTED_PATHS + ENUMERATED_PATHS:
        assert spec.value(path) or path == "metadata.c0a_draft_scope"
    assert spec.value("merne.merne_value") == "1/500"

    # (5) the four inserted leaves sit at the end of the seeds section (before ``proposer:``)
    tail = after.split("\n")
    proposer_line = tail.index("proposer:")
    inserted_lines = {path.rsplit(".", 1)[-1] + ":" for path in INSERTED_PATHS}
    last_insert = max(
        index for index, line in enumerate(tail[:proposer_line]) if line.strip() in inserted_lines
    )
    assert last_insert < proposer_line


def test_the_canonical_tree_changes_only_on_the_enumerated_leaves() -> None:
    """The canonical hash changes because of the enumerated leaves and nothing else."""
    fills = synthetic_fills()
    before_tree = parse_search_spec(draft_spec_text()).tree
    after_tree = parse_search_spec(apply_fills(draft_spec_text(), fills)).tree
    before_leaves = dict(iter_parameters(before_tree))
    after_leaves = dict(iter_parameters(after_tree))
    # the only new paths are the four reserved seeds leaves; nothing is dropped
    assert set(after_leaves) - set(before_leaves) == set(INSERTED_PATHS)
    assert set(before_leaves) - set(after_leaves) == set()
    # every other leaf's node (value/source/note) is identical
    for path, node in before_leaves.items():
        if path in set(ENUMERATED_PATHS):
            continue
        assert after_leaves[path] == node, path
    # and the enumerated leaves carry exactly the declared values/sources/notes
    for fill in fills:
        node = after_leaves[fill.path]
        assert node["value"] == fill.value, fill.path
        assert node["source"] == fill.source, fill.path
        assert node.get("note") == fill.note, fill.path


def test_two_applications_are_byte_identical() -> None:
    before = draft_spec_text()
    fills = synthetic_fills()
    first = apply_fills(before, fills)
    second = apply_fills(before, fills)
    assert first == second
    # and re-applying an identical fill set to an unfilled copy can never drift
    assert parse_search_spec(first).sha256 == parse_search_spec(second).sha256


def test_the_canonical_hash_changes_only_through_edits() -> None:
    before = draft_spec_text()
    after = apply_fills(before, synthetic_fills())
    before_hash = parse_search_spec(before).sha256
    after_hash = parse_search_spec(after).sha256
    assert before_hash != after_hash
    # a no-op edit set is refused: every fill must declare a path (an empty set is a no-op)
    assert apply_fills(before, ()) == before


def test_an_existing_filled_spec_is_refused_by_the_fill_tool_anchor_rule() -> None:
    """Re-running the block-inserting fills on an already-filled text refuses (the c0b guard)."""
    before = draft_spec_text()
    fills = synthetic_fills()
    after = apply_fills(before, fills)
    with pytest.raises(SpecFillError, match="already exists"):
        apply_fills(after, fills)


def test_the_measured_digest_flows_into_the_fill(tmp_path: Path) -> None:
    """A real lock's digest can be written through the tool (the phase-2 wiring rehearsal)."""
    matrix = write_matrix(tmp_path / "matrix.json", matrix_document(panel_rows()))
    lock = measure_partition_lock(matrix, request=SYNTH_REQUEST)
    fills = (
        LeafFill(
            path="partition.coverage_digest",
            value=lock.fills()["partition.coverage_digest"],
            source="[G p.13, 21]; PD30",
            note="wiring rehearsal (tests only)",
        ),
    )
    after = apply_fills(draft_spec_text(), fills)
    assert parse_search_spec(after).value("partition.coverage_digest") == lock.matrix_sha256


# ------------------------------------------------------------------------------- the refusals
@pytest.mark.parametrize(
    ("text", "message"),
    [
        pytest.param("a: 1\r\n", "carriage return", id="crlf"),
        pytest.param("  a:\n\tvalue: 1\n", "tab", id="tab"),
        pytest.param("a:\n  - item\n", "not a key line", id="list_item"),
        pytest.param("a:\n   value: 1\n", "odd indent", id="odd_indent"),
        pytest.param("  a:\n    value: 1\n", "no parent", id="indent_without_parent"),
        pytest.param("a:\n    b: 1\n", "one level", id="skipped_level"),
        pytest.param("a:\n  value: 1\na:\n  value: 2\n", "duplicate path", id="duplicate"),
    ],
)
def test_unsplicable_shapes_refuse(text: str, message: str) -> None:
    with pytest.raises(SpecFillError, match=message):
        leaf_paths(text)


def test_an_unknown_path_without_an_anchor_refuses() -> None:
    fill = LeafFill(path="seeds.not_there", value="1", source="PD39")
    with pytest.raises(SpecFillError, match="insert_after"):
        apply_fills(draft_spec_text(), (fill,))


def test_an_unknown_anchor_refuses() -> None:
    fill = LeafFill(path="seeds.new_leaf", value="1", source="PD39", insert_after="seeds.absent")
    with pytest.raises(SpecFillError, match="anchor"):
        apply_fills(draft_spec_text(), (fill,))


def test_a_section_target_refuses() -> None:
    fill = LeafFill(path="seeds", value="1", source="PD39")
    with pytest.raises(SpecFillError, match="section"):
        apply_fills(draft_spec_text(), (fill,))


def test_two_fills_for_one_path_refuse() -> None:
    fill = LeafFill(path="metadata.status", value="FROZEN_v1", source="PD30")
    with pytest.raises(SpecFillError, match="unique"):
        apply_fills(draft_spec_text(), (fill, fill))


def test_replacing_and_inserting_at_once_refuses() -> None:
    fill = LeafFill(path="metadata.status", value="x", source="PD30", insert_after="seeds")
    with pytest.raises(SpecFillError, match="already exists"):
        apply_fills(draft_spec_text(), (fill,))


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"path": "", "value": "1", "source": "PD30"}, id="empty_path"),
        pytest.param({"path": "a.b", "value": "", "source": "PD30"}, id="empty_value"),
        pytest.param({"path": "a.b", "value": "1", "source": "  "}, id="empty_source"),
        pytest.param({"path": "a.b", "value": "a\nb", "source": "PD30"}, id="multiline_value"),
        pytest.param({"path": "a.b", "value": "1", "source": "PD30", "note": " "}, id="blank_note"),
        pytest.param({"path": "a.b", "value": 3, "source": "PD30"}, id="non_string_value"),
    ],
)
def test_a_malformed_fill_refuses(kwargs: dict[str, object]) -> None:
    with pytest.raises(SpecFillError):
        LeafFill(**kwargs)  # type: ignore[arg-type]


def test_a_written_value_is_a_quoted_string_the_loader_reads_exactly() -> None:
    """The loader's float rule can never be bypassed: the writer emits a quoted scalar."""
    before = draft_spec_text()
    after = apply_fills(before, (LeafFill(path="merne.merne_value", value="0.05", source="PD46"),))
    spec = parse_search_spec(after)
    assert spec.value("merne.merne_value") == "0.05"
    assert '    value: "0.05"' in after


def test_the_fill_tool_never_mutates_its_input_and_the_real_spec_is_frozen() -> None:
    """The tool is pure; the real file on disk is C5's re-issue of C0b's freeze (today v4)."""
    spec = load_search_spec(REAL_SPEC)
    assert spec.value("metadata.status") == FROZEN_STATUS == "FROZEN_v4"
    assert require_frozen(spec).sha256 == spec.sha256
    # the recorded DRAFT text is still fillable (the flip's input of record), and the real file's
    # bytes are untouched by any of this
    draft = draft_spec_text()
    assert apply_fills(draft, synthetic_fills()) != draft
    assert parse_search_spec(draft).value("metadata.status") == "DRAFT_v1"
    with pytest.raises(SearchSpecError):
        require_frozen(parse_search_spec(draft))
    assert REAL_SPEC.read_text(encoding="utf-8") == real_spec_text()
