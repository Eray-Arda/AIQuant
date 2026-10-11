"""The closed refusal-code and null-reason vocabularies of the C1 registry and seal.

Guide basis: [G p.7] (a missing value carries a reason code; "missing is never zero"), [G p.21] (the
sealed boundary and the one-time receipt), [G p.26] (the append-only lifecycle, retries, the record
groups) and [G p.28] (the evaluation ceiling).

The labels here are **the fixture's**, not this module's invention: they are transcribed from
``tests/fixtures/hand/c1/00_inputs.yaml`` ``refusal_codes`` and ``null_reason_codes``
(``tests/fixtures/hand/c1/SCHEMA.md`` section 4 and 5). The fixture author defined the labels where
[G] gives the rule but no name; a test asserts that the enum set equals the fixture's set exactly,
so a label can never drift.

Every refusal raised by this package carries one of these codes; every ``null`` written by this
package carries one of the reason codes. The seven [G p.7] data-missing codes are **not** redefined
here: they live in :class:`aiquant.storage.reasons.MissingReason`, and :data:`NULL_REASONS` is the
union of that enum and :class:`RegistryReason`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from aiquant.storage.reasons import MissingReason

__all__ = [
    "APPEND_ONLY_TRIGGER_MESSAGE",
    "NULL_REASONS",
    "REGISTRY_REASONS",
    "RESULTS_UNREADABLE_MARKER",
    "UNIVERSE_EXCLUSION_MARKER",
    "RefusalCode",
    "RegistryReason",
    "is_null_reason",
]

#: The message every append-only trigger raises. It is the *observable* form of
#: :attr:`RefusalCode.APPEND_ONLY_OVERWRITE_REFUSED`: SQLite's ``RAISE(ABORT, ...)`` carries a
#: message, not a code, so the fixture's vocabulary names the refusal and this is the text a raw
#: connection sees. The message is the 0A one and is deliberately not changed: it is what the
#: existing guarantees and their tests assert.
APPEND_ONLY_TRIGGER_MESSAGE: Final = "append-only"

#: The trial marker for an array whose bytes do not match its pointer. This is a **diagnostic
#: marker, not a lifecycle state**: ``results_unreadable`` is deliberately absent from the closed
#: 12-state `[G p.26]` vocabulary, so it can never be inserted as a ``to_state``.
RESULTS_UNREADABLE_MARKER: Final = "results_unreadable"

#: The typed marker for a per-decision **universe exclusion** (ambiguity C2-A3).
#:
#: A per-decision universe exclusion is a *scope* condition, not a missing observation, so it
#: carries no `[G p.7]` missing-data code (PD44 distinguishes "skip the instrument from that
#: decision's cross-section" from "universe exclusion"). **The PB2 ``universe_member.exclusions``
#: row is the authority** for the exclusion codes; this constant is the single typed marker this
#: package exposes so that C2 and C3 name the condition identically instead of inventing a mapping.
#: C2's fixture records the same string in its R17 reading and leaves the convention to C1/C3.
UNIVERSE_EXCLUSION_MARKER: Final = "not_in_eligible_universe"


class RefusalCode(StrEnum):
    """Every refusal label of the C1 fixture (`00_inputs.yaml` ``refusal_codes``)."""

    # -- the `[G p.26]` lifecycle table -------------------------------------------------------
    TRANSITION_SELF_REFUSED = "TRANSITION_SELF_REFUSED"
    TRANSITION_SAME_GROUP_REFUSED = "TRANSITION_SAME_GROUP_REFUSED"
    TRANSITION_BACKWARD_REFUSED = "TRANSITION_BACKWARD_REFUSED"
    TRANSITION_SKIPS_PREREQUISITE = "TRANSITION_SKIPS_PREREQUISITE"
    TRANSITION_NOT_ALLOWED = "TRANSITION_NOT_ALLOWED"
    TRANSITION_INITIAL_INVALID = "TRANSITION_INITIAL_INVALID"
    TRANSITION_NOT_FROM_LATEST = "TRANSITION_NOT_FROM_LATEST"
    STATE_UNKNOWN = "STATE_UNKNOWN"
    # -- retries and append-only ---------------------------------------------------------------
    RETRY_NO_PREDECESSOR = "RETRY_NO_PREDECESSOR"
    RETRY_INPUTS_CLAIM_CONTRADICTED = "RETRY_INPUTS_CLAIM_CONTRADICTED"
    RETRY_PREDECESSOR_NOT_FAILED = "RETRY_PREDECESSOR_NOT_FAILED"
    APPEND_ONLY_OVERWRITE_REFUSED = "APPEND_ONLY_OVERWRITE_REFUSED"
    # -- budget --------------------------------------------------------------------------------
    BUDGET_CEILING_EXCEEDED = "BUDGET_CEILING_EXCEEDED"
    # -- the seal (`[G p.7, 21, 26]`) ------------------------------------------------------------
    SEALED_ROOT_REFERENCE = "SEALED_ROOT_REFERENCE"
    SEALED_READ_REFUSED_SEARCH_QUERY = "SEALED_READ_REFUSED_SEARCH_QUERY"
    SEALED_READ_REFUSED_REPORT_GENERATOR = "SEALED_READ_REFUSED_REPORT_GENERATOR"
    SEALED_READ_REFUSED_CACHE = "SEALED_READ_REFUSED_CACHE"
    REGION_OUT_OF_SCOPE = "REGION_OUT_OF_SCOPE"
    RECEIPT_NOT_WRITTEN = "RECEIPT_NOT_WRITTEN"
    HOLDOUT_USE_EXHAUSTED = "HOLDOUT_USE_EXHAUSTED"
    PROPOSER_HOLDOUT_PERFORMANCE_REFUSED = "PROPOSER_HOLDOUT_PERFORMANCE_REFUSED"
    # -- the v2 -> v3 migration (PD47) -----------------------------------------------------------
    MIGRATION_ROW_MUTATED = "MIGRATION_ROW_MUTATED"
    MIGRATION_ROW_DELETED = "MIGRATION_ROW_DELETED"
    MIGRATION_UNEXPECTED_OBJECT = "MIGRATION_UNEXPECTED_OBJECT"
    MIGRATION_ALREADY_AT_VERSION = "MIGRATION_ALREADY_AT_VERSION"
    MIGRATION_DDL_MISMATCH = "MIGRATION_DDL_MISMATCH"
    # -- result arrays --------------------------------------------------------------------------
    RESULTS_UNREADABLE = "RESULTS_UNREADABLE"


class RegistryReason(StrEnum):
    """The registry's null reasons, beyond the seven `[G p.7]` data-missing codes.

    ``00_inputs.yaml`` ``null_reason_codes.registry_reasons``. Each is a *reason code for an absent
    value*, never a stand-in for zero: a genuine zero is written as an exact 0.
    """

    NO_PREDECESSOR = "no_predecessor"
    NO_LLM_IN_0C = "no_llm_in_0c"
    FINAL_DECISION_PHASE1_ONLY = "final_decision_phase1_only"
    REAL_HOLDOUT_NOT_USED_IN_0C = "real_holdout_not_used_in_0c"
    NO_VALIDATION_REGION_IN_0C_CAMPAIGN = "no_validation_region_in_0c_campaign"
    NOT_REACHED = "not_reached"
    INITIAL_EVENT = "initial_event"
    NOT_COMPUTED_IN_C1 = "not_computed_in_c1"
    NO_TUNABLE_PARAMETERS = "no_tunable_parameters"
    COMPILATION_FAILED = "compilation_failed"


#: The registry's reason codes (the fixture's second vocabulary half).
REGISTRY_REASONS: Final[frozenset[str]] = frozenset(member.value for member in RegistryReason)

#: Every code a ``null`` value may carry: the seven `[G p.7]` codes plus the registry reasons.
NULL_REASONS: Final[frozenset[str]] = REGISTRY_REASONS | frozenset(
    member.value for member in MissingReason
)


def is_null_reason(code: object) -> bool:
    """Whether ``code`` is a member of the closed null-reason vocabulary.

    Args:
        code: the candidate reason code.

    Returns:
        ``True`` when ``code`` is one of the seven `[G p.7]` codes or a registry reason.
    """
    return isinstance(code, str) and code in NULL_REASONS
