"""The equity reconciliation packet (WP12, Gate A3 [G p.12]).

``compare`` holds the pure metric functions, ``attribution`` the [G p.12] fixed-order outlier
attribution, ``packet`` the real-data driver that writes ``reports/wp12/packet.{json,md}``.
Nothing here is an alpha claim: the deliverable is a reconciliation report.

See ``specs/wp12_design.md`` (frozen before the code) for the readings, the data contracts, the
invariants and the escalations.
"""
