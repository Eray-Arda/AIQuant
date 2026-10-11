"""Named errors of the WP3 accounting engines.

Every rejection carries a stable, upper-case ``code`` so that callers and tests can assert the
exact reason. Nothing here ever turns a failure into a fallback value (plan section 1, rule 7;
decision D8: unspecified cases U1-U12 must raise, never be handled implicitly).
"""

from __future__ import annotations

from enum import StrEnum

#: The seven reason codes of [G p.7] for a missing value. Mirrors
#: ``aiquant.storage.reasons.MissingReason`` (a unit test asserts equality); duplicated here so
#: that the engine does not depend on the storage package.
MISSING_REASONS: frozenset[str] = frozenset(
    {
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
        "unknown",
    }
)


class UnsupportedCode(StrEnum):
    """Codes for cases the approved conventions leave unspecified (U1-U12) or out of scope."""

    U1_NEGATIVE_CASH = "U1_NEGATIVE_CASH"
    U1_NON_POSITIVE_EQUITY = "U1_NON_POSITIVE_EQUITY"
    U2_HALF_MISSING_QUOTE = "U2_HALF_MISSING_QUOTE"
    U3_STALE_AGE_RULE = "U3_STALE_AGE_RULE"
    U4_PROCEEDS_AFTER_TERMINAL_DATE = "U4_PROCEEDS_AFTER_TERMINAL_DATE"
    U4_PARTIAL_OR_CONTINGENT_PROCEEDS = "U4_PARTIAL_OR_CONTINGENT_PROCEEDS"
    U4_REBALANCE_AFTER_UNRESOLVED_TERMINAL = "U4_REBALANCE_AFTER_UNRESOLVED_TERMINAL"
    U4_ACTION_AFTER_UNRESOLVED_TERMINAL = "U4_ACTION_AFTER_UNRESOLVED_TERMINAL"
    U4_MULTIPLE_UNRESOLVED_TERMINALS = "U4_MULTIPLE_UNRESOLVED_TERMINALS"
    U4_UNRESOLVED_SHORT_POSITION = "U4_UNRESOLVED_SHORT_POSITION"
    #: U5 same-day split and dividend is RESOLVED (D112, conventions v1.4) and implemented by both
    #: engines; only the remaining U5 limbs (pay-date, withholding, stock, special, in-kind) raise.
    U5_DIVIDEND_VARIANT = "U5_DIVIDEND_VARIANT"
    U6_NON_RAW_PRICE_BASIS = "U6_NON_RAW_PRICE_BASIS"
    U7_CASH_INTEREST = "U7_CASH_INTEREST"
    U7_BORROW_VARIANT = "U7_BORROW_VARIANT"
    U8_PARTIAL_FILL = "U8_PARTIAL_FILL"
    U8_LIQUIDITY_OR_RETRY = "U8_LIQUIDITY_OR_RETRY"
    U9_REVERSE_OR_FRACTIONAL_SPLIT = "U9_REVERSE_OR_FRACTIONAL_SPLIT"
    U10_EXTERNAL_FLOWS = "U10_EXTERNAL_FLOWS"
    U11_COST_SCENARIO = "U11_COST_SCENARIO"
    U12_LEVERAGE_CAP = "U12_LEVERAGE_CAP"
    U13_INVALID_BORROW_PROVENANCE = "U13_INVALID_BORROW_PROVENANCE"
    # v1.3 (D73, D74): combinations the conventions leave unresolved raise instead of choosing.
    U23_CORPORATE_ACTION_IN_FLAT_SEGMENT = "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT"
    U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN = "U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN"
    U26_NEW_DECISION_AT_PENDING_RETRY = "U26_NEW_DECISION_AT_PENDING_RETRY"
    U26_EXIT_STILL_BLOCKED_AT_RETRY = "U26_EXIT_STILL_BLOCKED_AT_RETRY"
    U26_RETRY_AFTER_UNFILLED_OVERRIDE = "U26_RETRY_AFTER_UNFILLED_OVERRIDE"
    U26_STALE_UNTIL_END_OF_SAMPLE = "U26_STALE_UNTIL_END_OF_SAMPLE"


class SchemaCode(StrEnum):
    """Codes for malformed scenario input (not a convention question, a data error)."""

    YAML_SYNTAX = "YAML_SYNTAX"
    YAML_FEATURE_NOT_ALLOWED = "YAML_FEATURE_NOT_ALLOWED"
    DUPLICATE_KEY = "DUPLICATE_KEY"
    UNQUOTED_DATE = "UNQUOTED_DATE"
    NOT_A_NUMBER = "NOT_A_NUMBER"
    FLOAT_NOT_ALLOWED = "FLOAT_NOT_ALLOWED"
    WRONG_TYPE = "WRONG_TYPE"
    MISSING_KEY = "MISSING_KEY"
    UNKNOWN_KEY = "UNKNOWN_KEY"
    BAD_VALUE = "BAD_VALUE"
    BAD_DATE = "BAD_DATE"
    SCHEMA_VERSION = "SCHEMA_VERSION"
    SCENARIO_NAME_MISMATCH = "SCENARIO_NAME_MISMATCH"
    CURRENCY_NOT_USD = "CURRENCY_NOT_USD"
    COST_RATE_INCONSISTENT = "COST_RATE_INCONSISTENT"
    DUPLICATE_ID = "DUPLICATE_ID"
    SESSIONS_NOT_INCREASING = "SESSIONS_NOT_INCREASING"
    QUOTE_ASSET_MISMATCH = "QUOTE_ASSET_MISMATCH"
    NON_POSITIVE_PRICE = "NON_POSITIVE_PRICE"
    MISSING_REASON_REQUIRED = "MISSING_REASON_REQUIRED"
    MISSING_REASON_UNEXPECTED = "MISSING_REASON_UNEXPECTED"
    UNKNOWN_MISSING_REASON = "UNKNOWN_MISSING_REASON"
    UNKNOWN_ASSET = "UNKNOWN_ASSET"
    UNLISTED_DATE = "UNLISTED_DATE"
    DECISION_WITHOUT_EXECUTION_SESSION = "DECISION_WITHOUT_EXECUTION_SESSION"
    DUPLICATE_DECISION_DATE = "DUPLICATE_DECISION_DATE"
    DUPLICATE_CORPORATE_ACTION = "DUPLICATE_CORPORATE_ACTION"
    OVERRIDE_NOT_APPLICABLE = "OVERRIDE_NOT_APPLICABLE"
    RECOVERY_SCENARIOS_REQUIRED = "RECOVERY_SCENARIOS_REQUIRED"
    RECOVERY_SCENARIOS_UNEXPECTED = "RECOVERY_SCENARIOS_UNEXPECTED"
    RECOVERY_FRACTION_RANGE = "RECOVERY_FRACTION_RANGE"
    QUOTE_AFTER_TERMINATION = "QUOTE_AFTER_TERMINATION"
    PORTFOLIO_LABEL_EXPOSURE_MISMATCH = "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"
    YAML_TOO_DEEP = "YAML_TOO_DEEP"
    SESSION_NOT_NYSE = "SESSION_NOT_NYSE"
    SESSION_GAP = "SESSION_GAP"
    # v1.3 segment tags (C24, C25, D73): whole-run rejections before any event.
    SEGMENT_TAG_MISSING = "SEGMENT_TAG_MISSING"
    SEGMENT_TAG_UNKNOWN = "SEGMENT_TAG_UNKNOWN"
    FLAT_SEGMENT_CARRIES_LABEL = "FLAT_SEGMENT_CARRIES_LABEL"
    FLAT_SEGMENT_NONZERO_TARGET = "FLAT_SEGMENT_NONZERO_TARGET"
    SEGMENT_LABEL_CONFLICT = "SEGMENT_LABEL_CONFLICT"
    SEGMENT_LABEL_MIXED = "SEGMENT_LABEL_MIXED"
    #: Engineering name (not fixtured, D73 U15): scenario-level label in a segmented run.
    SCENARIO_LABEL_IN_SEGMENTED_RUN = "SCENARIO_LABEL_IN_SEGMENTED_RUN"


class ScenarioError(Exception):
    """Base class of every rejection of a scenario. ``code`` is stable; ``location`` is a path."""

    def __init__(self, code: str, message: str, location: str = "") -> None:
        self.code = str(code)
        self.location = location
        self.detail = message
        where = f" at {location}" if location else ""
        super().__init__(f"{self.code}{where}: {message}")


class ScenarioSchemaError(ScenarioError):
    """The scenario file is malformed (wrong type, missing key, inconsistent data)."""

    def __init__(self, code: SchemaCode, message: str, location: str = "") -> None:
        super().__init__(code, message, location)


class UnsupportedScenarioError(ScenarioError):
    """The scenario uses a case the approved conventions leave out of scope (U1-U12, D8)."""

    def __init__(self, code: UnsupportedCode, message: str, location: str = "") -> None:
        super().__init__(code, message, location)


class DoubleCountedDividendError(ScenarioError):
    """A non-raw price series was combined with an explicit dividend (C08, P11, [G p.8])."""

    CODE = "DOUBLE_COUNTED_DIVIDEND"

    def __init__(self, asset: str, price_basis: str, location: str = "") -> None:
        super().__init__(
            self.CODE,
            f"asset {asset} has price_basis {price_basis!r} (not raw) and an explicit dividend; "
            "crediting the dividend again would double count it. Use raw prices with the "
            "explicit dividend, or a verified total-return series without one [G p.8]",
            location,
        )
        self.asset = asset
        self.price_basis = price_basis


class TerminatedWithoutEventError(ScenarioError):
    """A held or targeted asset has a ``terminated`` quote but no terminal event (C23, D18).

    [G p.8, "Terminated securities"]: "Do not drop a position when its data end or liquidate at a
    conveniently chosen last price without evidence. Record the terminal event, available proceeds
    and timing." A terminated quote is not evidence of proceeds, so the whole run is rejected.
    """

    CODE = "TERMINATED_WITHOUT_EVENT"

    def __init__(self, asset: str, session: str, kind: str) -> None:
        super().__init__(
            self.CODE,
            f"asset {asset} has a quote with missing_reason 'terminated' on {session} and is "
            f"{kind}, but the input has no terminal_events entry for it with "
            f"effective_date <= {session}; a terminated position is never carried stale and "
            "never dropped or liquidated without evidence [G p.8]. Add the terminal event "
            "(known proceeds, or unknown proceeds with recovery scenarios)",
            session,
        )
        self.asset = asset
        self.session = session
        self.kind = kind


class ToleranceNotSpecifiedError(ValueError):
    """The vector engine was called without an explicit ``ToleranceSpec`` (``engine.ledger``).

    [G p.12] fixes 1e-10 only for small Float64 fixtures and says to investigate larger production
    rounding differences at their actual cash scale. The production value is
    ``aiquant.engine.ledger.production_tolerance`` (decision D51); no default is provided on
    purpose (decision D20), the caller states the scale.
    """


class LedgerIdentityError(ArithmeticError):
    """The ledger identity dE = dividends - costs - borrow + price_pnl failed beyond tolerance."""
