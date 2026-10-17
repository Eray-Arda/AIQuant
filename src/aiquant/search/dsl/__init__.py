"""The Phase 0C DSL: typed grammar, canonicaliser, compiler and the reference library ([G p.27]).

The public surface is the compiled object the C3 evaluator accepts plus the pieces a caller needs
to compile, to read a refusal and to re-derive the reference-library arrays::

    from aiquant.search.dsl import compile_source, load_limits, try_compile_source

    limits = load_limits()                      # the only file read in this sub-package
    program = compile_source(text, limits=limits)
    program.canonical_hash, program.max_lookback_days, program.parameter_count
    program.nodes                               # typed nodes: type, unit, history, availability
    program.dependency_graph                    # nodes, edges, roots, fields, source tables
    program.validation_report.as_dict()         # the registry-ready [G p.27] report

``try_compile_source`` returns a :class:`~aiquant.search.dsl.errors.Refusal` instead of raising, the
path the C6 runner records rejection reasons with.

Design decisions, the ratified readings and the canonicalisation rules are frozen in
``specs/c2_design.md``; the fixture schema and its derivations live in
``tests/fixtures/hand/c2/SCHEMA.md``.
"""

from __future__ import annotations

from aiquant.search.dsl.canonical import (
    canonical_expression,
    canonical_hash,
    canonical_lines,
    canonical_text,
    fold_literals,
    normalise_expression,
)
from aiquant.search.dsl.compiler import (
    COMPILER_VERSION,
    CompiledProgram,
    DependencyGraph,
    FieldResolution,
    FoldBinding,
    ScalerFit,
    StrategyBlock,
    TypedNode,
    ValidationReport,
    WindowUse,
    accept_for_evaluation,
    compile_source,
    compile_with_folds,
    try_compile_source,
    validate_scaler_fold_scoping,
)
from aiquant.search.dsl.errors import (
    MISSING_MARKERS,
    REASON_CODES,
    DslError,
    DslRefusalError,
    MissingMarker,
    MissingReason,
    Refusal,
    RefusalCode,
    RefusalStage,
    UncompiledExpressionError,
)
from aiquant.search.dsl.grammar import (
    BLOCK_KEYS,
    FROZEN_OPERATORS,
    Expr,
    ExprKind,
    ParsedUnit,
    Token,
    TokenKind,
    parse_expression,
    parse_unit,
    tokenize,
)
from aiquant.search.dsl.library import (
    REFERENCE_LIBRARY,
    ComparableKey,
    ExactRoot,
    Missing,
    Panel,
    ReferenceExpression,
    derive_returns,
    evaluate,
    evaluate_all,
)
from aiquant.search.dsl.limits import DslLimits, load_limits
from aiquant.search.dsl.types import (
    ARITHMETIC_SERIES_OPERATORS,
    FIELDS,
    NODE_TYPES,
    Availability,
    AvailabilityKind,
    FieldSpec,
    NodeType,
    UnitDimension,
    UnitInputs,
    classify_availability,
    field_spec,
    last_settlement_before,
    newest_input_instant,
    parameter_symbols,
    refuse_non_strict,
    resolve_alias,
    unit_inputs,
    validate_field_table,
)

__all__ = [
    "ARITHMETIC_SERIES_OPERATORS",
    "BLOCK_KEYS",
    "COMPILER_VERSION",
    "FIELDS",
    "FROZEN_OPERATORS",
    "MISSING_MARKERS",
    "NODE_TYPES",
    "REASON_CODES",
    "REFERENCE_LIBRARY",
    "Availability",
    "AvailabilityKind",
    "ComparableKey",
    "CompiledProgram",
    "DependencyGraph",
    "DslError",
    "DslLimits",
    "DslRefusalError",
    "ExactRoot",
    "Expr",
    "ExprKind",
    "FieldResolution",
    "FieldSpec",
    "FoldBinding",
    "Missing",
    "MissingMarker",
    "MissingReason",
    "NodeType",
    "Panel",
    "ParsedUnit",
    "ReferenceExpression",
    "Refusal",
    "RefusalCode",
    "RefusalStage",
    "ScalerFit",
    "StrategyBlock",
    "Token",
    "TokenKind",
    "TypedNode",
    "UncompiledExpressionError",
    "UnitDimension",
    "UnitInputs",
    "ValidationReport",
    "WindowUse",
    "accept_for_evaluation",
    "canonical_expression",
    "canonical_hash",
    "canonical_lines",
    "canonical_text",
    "classify_availability",
    "compile_source",
    "compile_with_folds",
    "derive_returns",
    "evaluate",
    "evaluate_all",
    "field_spec",
    "fold_literals",
    "last_settlement_before",
    "load_limits",
    "newest_input_instant",
    "normalise_expression",
    "parameter_symbols",
    "parse_expression",
    "parse_unit",
    "refuse_non_strict",
    "resolve_alias",
    "tokenize",
    "try_compile_source",
    "unit_inputs",
    "validate_field_table",
    "validate_scaler_fold_scoping",
]
