"""The Gate A record's typed failures.

One error type for the work package: every failure mode listed in ``specs/wp13_design.md``
section 7 raises :class:`GateAError` (or :class:`jsonschema_lite.SchemaError` for the record's own
schema, which is a ``ValueError``). Nothing here is caught and swallowed: an absent input, a digest
that does not match its recorded pin, a failing check or a malformed register row stops the build
and writes no partial record. There is never a fallback number and never a placeholder commit.
"""

from __future__ import annotations

__all__ = ["GateAError"]


class GateAError(RuntimeError):
    """A Gate A record cannot be built from the inputs as they stand."""
