"""The factor runner (phase 1): per-month counts and signal distributions, no performance.

``run_phase1`` builds, for every month-end decision date, the WP8 universe and gate, the momentum
and low-volatility formations and the published counts and distributions ([G p.9]: "Publish both the
eligible count and the fraction excluded each month"; [G p.10]: "Plot signal distributions and
eligible counts before performance plots"). No return, spread or performance number is computed or
written here (phase 2 is a separate entry point); ``specs/runner_design.md`` is the contract.
"""
