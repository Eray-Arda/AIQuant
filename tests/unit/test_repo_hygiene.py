"""Repository hygiene: no oversized file may sit in the committed tree.

The project convention is that committed reports are aggregates and summaries; per-security detail
lives in the gitignored ``data/`` zone (``reports/`` holds "permitted outputs only"). The first
real-data performance report was 68.9 MB in one JSON (D107 follow-up) and exceeded GitHub's warning
threshold before the split; this guard makes such a regression fail ``make check`` instead of being
noticed on a push. Source PDFs under ``docs/sources/`` are the only large-file exception: research
source documents, not generated outputs.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Generated/committed outputs must stay small. Raised 10 -> 24 MiB by the controller on
#: 2026-10-12 for the PB5 frozen baselines (the one committed artifact that is per-day detailed by
#: design): measured on the real 200-day probe under the class-7 serialization rules, the report is
#: ~2.7 MiB span-invariant identity header + 3.0-5.5 KiB/day, so the full 2,376-day span estimates
#: to 13-16 MiB (the markdown twin stays ~2 MiB: its 2 MB header is span-invariant). The absolute
#: cap below still catches the accidents this test exists for (68.9 MB / 276 MB incidents).
#: MEASURED 2026-10-15 (D138): the real full-span artifact is **47.1 MiB** (49,395,798 bytes) — the
#: estimate was 2-3x low, the bulk being per-day records whose values are still exact text in the
#: fields the class-7 encoding does not cover. It is admitted by the NAMED exception below (the
#: default stays 24 MiB for everything else); the absolute cap still applies.
DATA_BUDGET_BYTES = 24 * 1024 * 1024
#: Everything (source PDFs included) must stay under the repository-size absolute cap.
ABSOLUTE_BUDGET_BYTES = 50 * 1024 * 1024
#: Documented, one-off exceptions to the data budget: the frozen crypto baselines are the project's
#: central evidence artifact and are per-day detailed by design (D138); admitted up to the absolute
#: cap. A follow-up optimization (encoding the remaining per-day fields) would remove the need.
DATA_BUDGET_EXCEPTIONS: dict[str, int] = {
    "reports/pb5/baselines.json": ABSOLUTE_BUDGET_BYTES,
}

_SKIP_TOP = {
    ".git",
    ".venv",
    "data",  # gitignored by design
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hypothesis",
    ".claude",  # agent worktrees and vendored skills are not committed outputs
    "Project Documents",  # the user's untracked source folder
}
_PDF_EXEMPT = ("docs/sources",)


def _files() -> list[Path]:
    out: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT)
        if rel.parts and rel.parts[0] in _SKIP_TOP:
            continue
        out.append(rel)
    return out


def test_no_committed_file_over_the_absolute_budget() -> None:
    offenders = [
        (str(rel), (REPO_ROOT / rel).stat().st_size)
        for rel in _files()
        if (REPO_ROOT / rel).stat().st_size > ABSOLUTE_BUDGET_BYTES
    ]
    assert not offenders, offenders


def test_no_committed_output_over_the_data_budget() -> None:
    offenders = []
    for rel in _files():
        if str(rel).replace("\\", "/").startswith(_PDF_EXEMPT):
            continue
        size = (REPO_ROOT / rel).stat().st_size
        budget = DATA_BUDGET_EXCEPTIONS.get(str(rel).replace("\\", "/"), DATA_BUDGET_BYTES)
        if size > budget:
            offenders.append((str(rel), size))
    assert not offenders, offenders
