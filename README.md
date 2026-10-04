# AI Quant: Phase 0A (equity validation)

Phase 0A asks one question: can this implementation reconstruct known equity signals?
Its products are fixed factor recipes, audited data and a reconciliation report, ending in a
signed Gate A record. It is **not an alpha search and makes no performance or alpha claim**.
The approved plan is `docs/plan_phase0a.md`; the governing guide is
`docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`. Start with
`docs/charter.md`.

## Run the checks

```
uv sync --frozen
make check      # ruff check, ruff format --check, mypy --strict src, pytest
```

`make fixtures`, `make acquire`, `make audit` and `make gate-a` are stubs that print
`not implemented yet: <WP>` and exit 2 until their work packages exist.

## Secrets (environment only, never committed)

| Variable | Used for |
|---|---|
| `SIMFIN_API_KEY` | SimFin FREE-tier API key (WP4) |
| `SEC_USER_AGENT` | Identifying User-Agent for SEC EDGAR, e.g. `"Name email@domain"` (WP6); the SEC adapter refuses to run without it |

Never put these in files, logs or commits (`.env` is gitignored).

## Data

`data/` is gitignored. **SimFin raw data and any other restricted data must never be committed
or published.** See `docs/data_license_register.md`. Only reproducible code, lawful manifests
and permitted outputs belong in the repository.
