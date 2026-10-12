"""The phase gate records.

* :mod:`aiquant.gates.gate_a` — the Gate A record (Phase 0A closure, WP13; [G p.2, 12, 34, 36]),
  built by ``make gate-a`` into ``reports/gate_a/`` from the committed artifacts.
* :mod:`aiquant.gates.checks` — the manifest-locked oracles the record re-runs and records.
* :mod:`aiquant.gates.jsonschema_lite` — the small JSON Schema check that enforces the record's
  own contract (``reports/gate_a/record_schema.json``).

The Gate C record (Phase 0C, ``reports/gate_c/``) is the C6 work package's; its schema is fixed by
C0a in ``reports/gate_c/record_schema.json``.
"""
