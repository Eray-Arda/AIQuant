"""A deliberately small JSON Schema check for the gate records.

The Gate A record contract lives in ``reports/gate_a/record_schema.json`` (the C0a pattern,
``reports/gate_c/record_schema.json``). The repository pins no JSON-Schema library, so this module
implements exactly the keyword subset the two records use and **rejects any keyword it does not
know**: a schema that grows an unsupported keyword fails here instead of being silently ignored
(that is the whole point — an unenforced constraint is a claim the record does not actually make).

Supported: ``$schema``, ``$id``, ``title``, ``description``, ``type`` (string or list), ``const``,
``enum``, ``required``, ``properties``, ``additionalProperties`` (boolean or a schema), ``items``,
``minItems``, ``maxItems``, ``minProperties``, ``propertyNames``, ``minLength``, ``pattern``,
``minimum``, ``maximum``.

Deliberately unsupported (they raise ``SchemaError`` rather than pass silently): ``$ref``,
``oneOf``, ``anyOf``, ``allOf``, ``not``, ``if``/``then``/``else``, ``format``, ``uniqueItems``.
A record that needs one of them must say so in the design doc first.

Everything is pure and filesystem-free apart from the two loaders, so the checks are testable on
literal documents.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

__all__ = [
    "SCHEMA_DIALECT",
    "SchemaError",
    "load_schema",
    "validate",
    "validate_document",
]

#: The dialect every record schema in this repository declares.
SCHEMA_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"

#: Keywords that are annotations only (never enforced, never rejected).
_ANNOTATIONS: Final = frozenset({"$schema", "$id", "$comment", "title", "description"})

#: Keywords this checker enforces.
_SUPPORTED: Final = frozenset(
    {
        "type",
        "const",
        "enum",
        "required",
        "properties",
        "additionalProperties",
        "items",
        "minItems",
        "maxItems",
        "minProperties",
        "propertyNames",
        "minLength",
        "pattern",
        "minimum",
        "maximum",
    }
)

_JSON_TYPES: Final[Mapping[str, type[Any] | tuple[type[Any], ...]]] = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "null": type(None),
}


class SchemaError(ValueError):
    """A schema that uses an unsupported keyword, or a document that violates its schema."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _type_ok(value: Any, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return _is_number(value)
    if name == "boolean":
        return isinstance(value, bool)
    expected = _JSON_TYPES.get(name)
    if expected is None:
        raise SchemaError(f"unknown JSON type {name!r}")
    if expected is int and isinstance(value, bool):  # bool is an int subclass
        return False
    return isinstance(value, expected)


def _check_schema(schema: Mapping[str, Any], where: str) -> None:
    """Reject a schema keyword this checker does not enforce (never silently ignore it)."""
    for key in schema:
        if key in _ANNOTATIONS or key in _SUPPORTED:
            continue
        raise SchemaError(f"{where}: unsupported schema keyword {key!r}")
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, Mapping):
            raise SchemaError(f"{where}.properties must be an object")
        for name, sub in properties.items():
            _check_schema(sub, f"{where}.properties.{name}")
    if "items" in schema:
        _check_schema(schema["items"], f"{where}.items")
    if "propertyNames" in schema:
        _check_schema(schema["propertyNames"], f"{where}.propertyNames")
    if "additionalProperties" in schema:
        extra = schema["additionalProperties"]
        if isinstance(extra, bool):
            pass
        elif isinstance(extra, Mapping):
            _check_schema(extra, f"{where}.additionalProperties")
        else:
            raise SchemaError(f"{where}.additionalProperties must be a boolean or a schema")


def _display(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=True)
    return text if len(text) <= 120 else text[:117] + "..."


def _validate(value: Any, schema: Mapping[str, Any], path: str, errors: list[str]) -> None:
    where = path or "$"

    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: expected {_display(schema['const'])}, got {_display(value)}")
        return
    if "enum" in schema:
        allowed = schema["enum"]
        if not isinstance(allowed, Sequence) or isinstance(allowed, str):
            raise SchemaError(f"{where}: enum must be a list")
        if value not in allowed:
            errors.append(f"{where}: {_display(value)} is not one of {_display(allowed)}")
            return

    declared = schema.get("type")
    if declared is not None:
        names = [declared] if isinstance(declared, str) else list(declared)
        if not any(_type_ok(value, name) for name in names):
            errors.append(f"{where}: expected type {names}, got {type(value).__name__}")
            return

    if isinstance(value, str):
        minimum_length = schema.get("minLength")
        if minimum_length is not None and len(value) < minimum_length:
            errors.append(f"{where}: shorter than minLength {minimum_length}")
        pattern = schema.get("pattern")
        # `re.search`, not `fullmatch`: JSON Schema's `pattern` is unanchored (so a pattern that
        # must cover the whole string carries its own `^`/`$`).
        if pattern is not None and re.search(pattern, value) is None:
            errors.append(f"{where}: {_display(value)} does not match {pattern!r}")
    elif _is_number(value):
        minimum = schema.get("minimum")
        if minimum is not None and value < minimum:
            errors.append(f"{where}: {value} < minimum {minimum}")
        maximum = schema.get("maximum")
        if maximum is not None and value > maximum:
            errors.append(f"{where}: {value} > maximum {maximum}")

    if isinstance(value, Mapping):
        required = schema.get("required", ())
        errors.extend(
            f"{where}: missing required property {name!r}" for name in required if name not in value
        )
        minimum_properties = schema.get("minProperties")
        if minimum_properties is not None and len(value) < minimum_properties:
            errors.append(f"{where}: fewer than minProperties {minimum_properties}")
        names_schema = schema.get("propertyNames")
        if names_schema is not None:
            for name in value:
                _validate(name, names_schema, f"{where}.{name}", errors)
        properties = schema.get("properties", {})
        for name, sub in properties.items():
            if name in value:
                _validate(value[name], sub, f"{where}.{name}", errors)
        extra = schema.get("additionalProperties")
        if extra is False:
            errors.extend(
                f"{where}: additional property {name!r} is not allowed"
                for name in value
                if name not in properties
            )
        elif isinstance(extra, Mapping):
            for name in value:
                if name not in properties:
                    _validate(value[name], extra, f"{where}.{name}", errors)

    if isinstance(value, list):
        minimum_items = schema.get("minItems")
        if minimum_items is not None and len(value) < minimum_items:
            errors.append(f"{where}: fewer than minItems {minimum_items}")
        maximum_items = schema.get("maxItems")
        if maximum_items is not None and len(value) > maximum_items:
            errors.append(f"{where}: more than maxItems {maximum_items}")
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(value):
                _validate(item, item_schema, f"{where}[{index}]", errors)


def validate(document: Any, schema: Mapping[str, Any]) -> list[str]:
    """Every violation of ``schema`` by ``document``, in path order (empty list = conforms).

    Raises:
        SchemaError: the schema itself uses an unsupported keyword (never ignored).
    """
    _check_schema(schema, "$")
    errors: list[str] = []
    _validate(document, schema, "$", errors)
    return errors


def load_schema(path: Path) -> Mapping[str, Any]:
    """Load a record schema from JSON.

    Raises:
        SchemaError: the file is absent, is not a JSON object, or uses an unknown keyword.
    """
    if not path.is_file():
        raise SchemaError(f"the record schema is absent: {path}")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise SchemaError(f"{path} must hold a JSON object")
    _check_schema(document, "$")
    return document


def validate_document(document: Any, schema_path: Path) -> None:
    """Validate ``document`` against the schema at ``schema_path``.

    Raises:
        SchemaError: the schema is unusable, or the document violates it (the message lists every
            violation so a failure is diagnosable in one run).
    """
    schema = load_schema(schema_path)
    errors = validate(document, schema)
    if errors:
        joined = "\n  ".join(errors[:40])
        more = "" if len(errors) <= 40 else f"\n  ... and {len(errors) - 40} more"
        raise SchemaError(f"{schema_path}: the record violates its schema:\n  {joined}{more}")
