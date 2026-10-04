# Vendored skills

Source: https://github.com/jeffallan/claude-skills
Commit: 1be15d8064f88fc25216442406d40add8fd23b53 (version.json 0.4.18)
License: MIT (see LICENSE-claude-skills)

Vendored unmodified: fullstack-guardian, python-pro, test-master, pandas-pro, sql-pro,
debugging-wizard, code-reviewer, security-reviewer, secure-code-guardian.

Project overrides (take precedence over skill text, see docs/charter.md):
- Determinism: any nondeterministic test is a defect. Do NOT add retries/stabilization
  logic for "flaky" tests (overrides test-master step 4).
- fullstack-guardian frontend perspective is not applicable (no UI in Phase 0A); its
  design-doc, security-checklist and deliverables-checklist steps apply.
- Polars/DuckDB are the dataframe engines; pandas-pro patterns are applied by analogy.
