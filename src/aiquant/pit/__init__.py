"""Point-in-time statement-version join (WP7, Gate A2). Guide basis: [G p.6, 7, 11].

Design: ``specs/wp7_design.md``; conventions: ``specs/wp7_conventions.md``.

The join reads a persistent WP1 release (:class:`ReleaseSource`), never in-memory rows (D35).
The hindsight audit (W06 layer 2, not PIT) is deliberately NOT re-exported here: import it from
``aiquant.pit.hindsight`` so that nothing on the join path can depend on it.
"""

from aiquant.pit.availability import (
    DerivedClocks,
    derive_clocks_from_acceptance_timestamp,
    derive_clocks_from_filing_date,
    derive_clocks_reconstructed,
    event_time_from_period_end,
    published_at_from_filing_date,
)
from aiquant.pit.model import (
    AVAILABILITY_FLOOR_RULE,
    AvailabilityRuleError,
    FiscalPeriod,
    JoinRejectedError,
    JoinStatus,
    MissingDetail,
    Panel,
    PublishedAtPrecision,
    RejectionCode,
    Route,
    StatementVersion,
    StatementVersionSchemaError,
    VintageStatus,
    filing_date_availability,
    period_key,
    validate_dataset,
)
from aiquant.pit.parquet_io import (
    read_statement_version_parquet_bytes,
    rows_from_table,
    statement_versions_to_table,
    write_statement_version_parquet,
)
from aiquant.pit.periods import (
    PeriodRule,
    PeriodRuleError,
    is_stale,
    june_formation_rule,
    local_date_new_york,
    shift_months,
    staleness_cutoff,
)
from aiquant.pit.snapshots import (
    ReleaseSource,
    SnapshotContentMismatchError,
    UnknownSnapshotError,
    VerifiedRelease,
    load_verified_release,
    release_source_from_manifest,
)
from aiquant.pit.statement_versions import (
    JoinResult,
    Query,
    as_of_join,
    as_of_join_one,
    june_formation_join,
)

__all__ = [
    "AVAILABILITY_FLOOR_RULE",
    "AvailabilityRuleError",
    "DerivedClocks",
    "FiscalPeriod",
    "JoinRejectedError",
    "JoinResult",
    "JoinStatus",
    "MissingDetail",
    "Panel",
    "PeriodRule",
    "PeriodRuleError",
    "PublishedAtPrecision",
    "Query",
    "RejectionCode",
    "ReleaseSource",
    "Route",
    "SnapshotContentMismatchError",
    "StatementVersion",
    "StatementVersionSchemaError",
    "UnknownSnapshotError",
    "VerifiedRelease",
    "VintageStatus",
    "as_of_join",
    "as_of_join_one",
    "derive_clocks_from_acceptance_timestamp",
    "derive_clocks_from_filing_date",
    "derive_clocks_reconstructed",
    "event_time_from_period_end",
    "filing_date_availability",
    "is_stale",
    "june_formation_join",
    "june_formation_rule",
    "load_verified_release",
    "local_date_new_york",
    "period_key",
    "published_at_from_filing_date",
    "read_statement_version_parquet_bytes",
    "release_source_from_manifest",
    "rows_from_table",
    "shift_months",
    "staleness_cutoff",
    "statement_versions_to_table",
    "validate_dataset",
    "write_statement_version_parquet",
]
