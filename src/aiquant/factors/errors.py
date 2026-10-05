"""Named errors of the WP9 factor code (momentum signal and diagnostic portfolio).

Every rejection carries a stable, upper-case ``code`` so that callers and tests can assert the
exact reason. Nothing here turns a failure into a fallback value (plan section 1, rules 4 and 7:
missing is never zero, nondeterminism and silent repair are defects). See ``specs/wp9_design.md``
section 6.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["FactorError", "FactorErrorCode", "SignalIdentityError"]


class FactorErrorCode(StrEnum):
    """Stable codes of the rejections of ``aiquant.factors``."""

    SCHEMA_ERROR = "SCHEMA_ERROR"
    NOT_MONTH_END_SESSION = "NOT_MONTH_END_SESSION"
    MIXED_NUMBER_TYPES = "MIXED_NUMBER_TYPES"
    TOLERANCE_NOT_SPECIFIED = "TOLERANCE_NOT_SPECIFIED"
    SIGNAL_IDENTITY_DISAGREEMENT = "SIGNAL_IDENTITY_DISAGREEMENT"
    UNSUPPORTED_PRICE_BASIS = "UNSUPPORTED_PRICE_BASIS"
    UNVERIFIED_VENDOR_SERIES = "UNVERIFIED_VENDOR_SERIES"
    REBALANCE_UNAVAILABLE = "REBALANCE_UNAVAILABLE"
    MISSING_HOLDING_RETURN = "MISSING_HOLDING_RETURN"
    UNKNOWN_PORTFOLIO_LABEL = "UNKNOWN_PORTFOLIO_LABEL"
    NON_TERMINATING_WEIGHT = "NON_TERMINATING_WEIGHT"
    #: D53: signals, eligibility, ranking and legs are exact; float64 input is refused there.
    EXACT_PATH_REQUIRED = "EXACT_PATH_REQUIRED"
    #: D54: the WP8 gate (pre-exclusions, or the explicit synthetic-only sentinel) is mandatory.
    WP8_GATE_REQUIRED = "WP8_GATE_REQUIRED"
    #: D54 (review M1): the gate's decision date is not the formation session of the call.
    WP8_GATE_DATE_MISMATCH = "WP8_GATE_DATE_MISMATCH"
    #: D54 (review M1): the universe of the call is not the universe U the gate vouches for.
    WP8_GATE_UNIVERSE_MISMATCH = "WP8_GATE_UNIVERSE_MISMATCH"
    #: D55: a headline return was read although a terminal exposure is unresolved.
    UNRESOLVED_TERMINAL_EXPOSURE = "UNRESOLVED_TERMINAL_EXPOSURE"
    #: Review m6: a terminal event's effective date lies outside the holding month.
    TERMINAL_EVENT_OUTSIDE_HOLDING_MONTH = "TERMINAL_EVENT_OUTSIDE_HOLDING_MONTH"
    #: D68: a stale mark's last valid session lies after the holding month or before the formation.
    STALE_MARK_OUTSIDE_WINDOW = "STALE_MARK_OUTSIDE_WINDOW"
    #: WP10 P-L8: ``max_gap_sessions`` has no default; ``None`` is rejected before any signal.
    MAX_GAP_SESSIONS_NOT_SPECIFIED = "MAX_GAP_SESSIONS_NOT_SPECIFIED"
    #: WP10 U-L2 (undecided): a resolved terminal event on or before the formation close.
    UNSPECIFIED_RESOLVED_TERMINAL_EVENT = "UNSPECIFIED_RESOLVED_TERMINAL_EVENT"


class FactorError(ValueError):
    """A rejected input or a violated invariant; ``code`` names the reason."""

    def __init__(self, code: FactorErrorCode, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code


class SignalIdentityError(FactorError):
    """The product form and the TR ratio of the momentum signal disagree ([G p.10]).

    "Test that identity directly to catch an off-by-one error": a disagreement means the
    implementation is wrong, so nothing is returned and neither value is picked.
    """

    def __init__(
        self, security_id: str, formation_month: int, product: object, ratio: object
    ) -> None:
        super().__init__(
            FactorErrorCode.SIGNAL_IDENTITY_DISAGREEMENT,
            f"security {security_id}, formation month ordinal {formation_month}: "
            f"prod(1 + r_k) - 1 = {product!r} but TR_(t-2)/TR_(t-13) - 1 = {ratio!r}",
        )
        self.security_id = security_id
        self.formation_month = formation_month
        self.product = product
        self.ratio = ratio
