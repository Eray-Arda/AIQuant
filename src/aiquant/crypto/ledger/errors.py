"""Errors of the PB3 perpetual ledger (plan_phase0b PB3; [G p.7, p.17, p.19]).

Every failure carries its cause in the message; a missing or blocked value carries one of the seven
[G p.7] reason codes (:class:`aiquant.storage.reasons.MissingReason`) so that "missing" is never
silently zero. Nothing here is retrofitted to make a run pass: a ledger identity breach, a missing
observation that a read needs, an unsupported convention and a parity residual that cannot be
explained all stop the run.
"""

from __future__ import annotations

from aiquant.storage.reasons import MissingReason

__all__ = [
    "InputError",
    "LedgerError",
    "LedgerIdentityError",
    "MissingObservationError",
    "ParityBlockedError",
    "ProgramError",
    "UnsupportedConventionError",
]


class LedgerError(Exception):
    """Base class of the crypto ledger errors."""


class InputError(LedgerError, ValueError):
    """A typed input violates its contract (duplicate key, bad ordering, negative lot step)."""


class ProgramError(LedgerError, ValueError):
    """A declared program is inconsistent with the world (unknown instrument, unknown instant)."""


class UnsupportedConventionError(LedgerError, ValueError):
    """A convention that the frozen spec does not define was requested.

    The ledger never guesses: the settlement-mark convention (D98 vs the D86 alternative), the
    within-timestamp ordering (the two [G p.17] classes) and the account convention must be stated
    by the caller.
    """


class MissingObservationError(LedgerError):
    """A required observation is absent; the message carries the [G p.7] reason code.

    Attributes:
        instrument_id: The instrument whose read failed.
        instant_utc: The instant of the read.
        reason: One of the seven [G p.7] reason codes.
        detail: A short human-readable detail (never used as a substitute for the code).
    """

    def __init__(
        self,
        *,
        instrument_id: str,
        instant_utc: object,
        reason: MissingReason,
        detail: str,
    ) -> None:
        self.instrument_id = instrument_id
        self.instant_utc = instant_utc
        self.reason = reason
        self.detail = detail
        super().__init__(
            f"{instrument_id} at {instant_utc}: {reason.value} (missing is not zero; {detail})"
        )


class LedgerIdentityError(LedgerError):
    """The [G p.17] ledger identity failed at an event.

    The message lists every component so the breach can be investigated at its actual cash scale;
    the tolerance is never widened by the engine (it is an input of the run).
    """


class ParityBlockedError(LedgerError):
    """A slow-vs-fast residual is above its PD13 v2 bound at a non-rounding event.

    [G p.19]: "unexplained P&L residuals block promotion"; the plan's PD13 v2 keeps that rule
    regardless of the totals, so this is an error and not a warning.
    """
