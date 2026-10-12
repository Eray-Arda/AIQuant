"""The gate records' typed failures.

One error type per work package: every failure mode listed in ``specs/wp13_design.md`` section 7
raises :class:`GateAError`, and every failure mode listed in ``specs/pb6_design.md`` section 7
raises :class:`GateBError` (or :class:`jsonschema_lite.SchemaError` for a record's own schema, which
is a ``ValueError``). Nothing here is caught and swallowed: an absent input, a digest that does not
match its recorded pin, a failing check or a malformed register row stops the build and writes no
partial record. There is never a fallback number and never a placeholder commit.
"""

from __future__ import annotations

__all__ = ["GateAError", "GateBError"]


class GateAError(RuntimeError):
    """A Gate A record cannot be built from the inputs as they stand."""


class GateBError(RuntimeError):
    """A Gate B record cannot be built from the inputs as they stand (plan PB6)."""
