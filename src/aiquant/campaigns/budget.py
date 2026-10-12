"""The two budget authorities the campaign pipeline runs under (C1's ledger and a pure counter).

Design: ``specs/c6_design.md`` section 6. Authority: [G p.28] ("The scheduler refuses further
evaluations when the budget is exhausted"), [G p.35] (``unique_evaluations_max``) and plan C1 ("the
ceiling is a spec value, not a runtime argument").

* :class:`RegistryBudget` wraps C1's :class:`~aiquant.registry.trials.BudgetLedger`, so a *recorded*
  campaign's ceiling is enforced by the registry's own reservation rule (distinct canonical hashes,
  duplicates free, the refusal recorded in the same transaction).
* :class:`InMemoryBudget` implements the same rule without a registry, for a campaign that runs
  before its attempts are recorded (the parallel path: a worker never writes to the registry, and
  the parent records the same authorizations serially afterwards).

Both read the ceiling from the spec, refuse by raising
:class:`~aiquant.campaigns.errors.CampaignError` with ``BUDGET_CEILING_REACHED``, and treat a
duplicate hash as free (reading R4: the ceiling counts distinct canonical hashes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import BudgetLedger, RegistryBudgetError
from aiquant.search.spec import SearchSpec

__all__ = ["InMemoryBudget", "RegistryBudget", "spec_ceiling"]


def spec_ceiling(spec: SearchSpec) -> int:
    """The ``[G p.35]`` ceiling, read from the spec (never a runtime argument).

    Raises:
        CampaignError: the spec carries no usable ceiling.
    """
    try:
        ceiling = spec.value("search.unique_evaluations_max")
    except KeyError:
        raise CampaignError(
            "the search spec has no search.unique_evaluations_max: the ceiling is a spec value and "
            "is never supplied at runtime",
            CampaignRefusal.BUDGET_CEILING_REACHED,
        ) from None
    if not isinstance(ceiling, int) or isinstance(ceiling, bool) or ceiling <= 0:
        raise CampaignError(
            f"search.unique_evaluations_max must be a positive int, got {ceiling!r}",
            CampaignRefusal.BUDGET_CEILING_REACHED,
        )
    return ceiling


@dataclass(slots=True)
class InMemoryBudget:
    """The deterministic counter: distinct hashes against the spec ceiling, duplicates free."""

    ceiling: int
    used: set[str] = field(default_factory=set)

    def authorize(self, canonical_hash: str, *, code_commit: str) -> None:
        """Authorize one evaluation (a duplicate adds nothing).

        Raises:
            CampaignError: the projection would exceed the ceiling.
        """
        del code_commit
        if canonical_hash in self.used:
            return
        if len(self.used) + 1 > self.ceiling:
            raise CampaignError(
                f"the evaluation of {canonical_hash} would raise the campaign's "
                "authorized count to "
                f"{len(self.used) + 1}, above the ceiling {self.ceiling} ([G p.28, 35])",
                CampaignRefusal.BUDGET_CEILING_REACHED,
            )
        self.used.add(canonical_hash)


@dataclass(slots=True)
class RegistryBudget:
    """C1's ledger as the pipeline's authority: the registry's own reservation rule decides."""

    ledger: BudgetLedger
    campaign_id: str

    @classmethod
    def open(cls, registry: Registry, campaign_id: str, spec: SearchSpec) -> RegistryBudget:
        """Build the authority over an open registry and an already-recorded campaign."""
        return cls(ledger=BudgetLedger(registry, campaign_id, spec), campaign_id=campaign_id)

    def authorize(self, canonical_hash: str, *, code_commit: str) -> None:
        """Authorize one evaluation through C1's ledger.

        Raises:
            CampaignError: the ledger refused (the ceiling is exhausted); nothing was recorded.
        """
        try:
            self.ledger.authorize(canonical_hash, code_commit=code_commit)
        except RegistryBudgetError as exc:
            raise CampaignError(
                f"{exc} (campaign {self.campaign_id})",
                CampaignRefusal.BUDGET_CEILING_REACHED,
            ) from None

    @property
    def ceiling(self) -> int:
        """The ceiling the ledger read from the spec."""
        return self.ledger.ceiling

    @property
    def used(self) -> int:
        """The distinct hashes that actually ran, per the registry."""
        return self.ledger.used

    @property
    def authorized(self) -> int:
        """The distinct hashes the ledger has authorized (its reservation log), monotone."""
        return self.ledger.authorized

    def as_decision(self) -> Any:  # pragma: no cover - a convenience kept for an inspector
        """The ledger's own object (a caller that wants the registry's counts)."""
        return self.ledger
