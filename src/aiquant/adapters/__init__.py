"""Data adapters (WP4/WP5/WP6: SimFin, French, OSAP, JKP, SEC EDGAR, shared HTTP layer).

Guide basis: [G p.5, 6, 12]. Design: ``specs/wp5_design.md``.

Benchmark frames (French, OSAP, JKP) have NO ``available_at``: they are published research
series whose history is rebuilt at each release, not point-in-time observations. They must never
feed decision logic; they are comparison material only (``units.UnitFrame`` refuses a frame that
carries an ``available_at`` column).
"""
