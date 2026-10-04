# Exceptions Register (Phase 0A)

Status: WP0 template, dated 2026-10-04. **No exceptions have been opened yet.**

## Rule ([G p.34], "Exceptions must be narrow")

> A limitation can permit unrelated progress. Missing historical equity market capitalization need not prevent testing crypto funding arithmetic. It does prevent claiming that the size/value-weighted equity construction is verified. Missing mark prices might allow a descriptive unlevered return comparison; they do not establish realistic liquidation modeling.
>
> For each exception write the missing evidence, the claim it prevents, the work still permitted, the chosen fallback and the condition for closure. Put that exception on the report's first-page summary as well as in the technical appendix. An exception that affects a finalist's net return or tradability cannot be hidden in a footnote.

Also [G p.6]: "A data limitation is different from an engine failure and should appear in the 0A gate decision." And [G p.12]: preserve the original failed results, subsequent repairs and changed data versions in the registry.

## How to use

1. Open an exception by appending a row with the next ID (X1, X2, ...). Never delete or rewrite a row; close it by filling `closed_on` and `closure_evidence`, or supersede it with a new row.
2. Keep each exception as narrow as the evidence allows: name the single claim it prevents and the work that remains permitted.
3. Every open exception appears on the first-page summary of the reconciliation report and in the Gate A record (plan WP13).
4. Record the decision in `docs/decision_log.md` when an exception is opened or closed.

## Register

| ID | opened_on | missing evidence | claim prevented | work still permitted | fallback | closure condition | gate / WP | closed_on | closure_evidence |
|---|---|---|---|---|---|---|---|---|---|
| (none) | | | | | | | | | |

## Field definitions

| Field | Meaning |
|---|---|
| ID | Sequential identifier, never reused |
| opened_on | Date opened (YYYY-MM-DD) |
| missing evidence | Exactly what evidence is absent (for example "original-vintage statements for the audit names") |
| claim prevented | The specific claim that cannot be made while the evidence is missing |
| work still permitted | Unrelated or descriptive work that may proceed |
| fallback | The chosen substitute (for example "exploratory accounting panel, flagged `exclude_from_PIT_claim`") |
| closure condition | The observable condition that closes the exception |
| gate / WP | Gate (A1, A2, A3) and work package affected |
| closed_on / closure_evidence | Filled on closure, with a pointer to the evidence |
