"""The byte-preserving spec-filling tool (C0b; ``specs/c0b_design.md`` C0b-12).

``specs/search_spec.yaml`` is the frozen record: C0b's flip must fill the enumerated leaves and
change **nothing else** — not a comment, not a blank line, not the quoting style of a leaf it does
not own. A ``yaml.safe_dump`` round-trip cannot promise that (it normalises comments, order and
quoting), so this module edits the *text*: it scans the file's own uniform two-space style, splices
a leaf's **body** (the lines after its key line) or inserts a reserved leaf at the end of a
section's span, and returns the original text with exactly those lines replaced.

The scanner refuses anything it cannot splice safely (a tab, a CRLF file, an odd indent, a
non-key line inside a mapping, a duplicate path, a leaf whose children are not ``value``/
``unresolved``/``source``/``note``) — a refusal is always better than a corrupted frozen record.
Values are **strings only**: every C0b fill is a quoted string, so no YAML float can ever be
written and the exactness rule (C0b-6) cannot be bypassed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

__all__ = [
    "LEAF_CHILD_KEYS",
    "LeafFill",
    "SpecFillError",
    "apply_fills",
    "leaf_bodies",
    "leaf_paths",
    "leaf_spans",
    "render_block",
]

_KEY_RE: Final = re.compile(r"^(?P<indent> *)(?P<key>[A-Za-z_][A-Za-z0-9_]*):(?P<tail>.*)$")
_LEAF_KEYS: Final = frozenset({"value", "unresolved"})
LEAF_CHILD_KEYS: Final = frozenset({"value", "unresolved", "source", "note"})


class SpecFillError(ValueError):
    """A spec-fill refusal (the frozen file is never spliced on an unverified shape)."""


@dataclass(frozen=True, slots=True)
class LeafFill:
    """One leaf to write: its dotted path, the exact value, the source and an optional note.

    ``insert_after`` names the dotted path of the **section or leaf** whose span end the new leaf
    is inserted at (required when the target path does not exist yet; refused when both apply).
    After a section the new leaf lands inside it (one level deeper, at the end of its span); after
    a leaf it lands at that leaf's own level (as the next sibling, which chains a block of new
    leaves in one deterministic pass).

    Exactly one of ``value`` (a quoted string scalar) and ``value_items`` (an **inline list** of
    quoted strings, rendered ``value: ["a", "b"]`` on one line) must be given. The list form is the
    C5 extension: ``specs/search_spec.yaml``'s vector leaves are lists of strings, and the scanner's
    line grammar admits an inline list (it admits no block-list items — a ``- "item"`` line is not
    a key line and is refused, which is why the list form is inline by construction).
    """

    path: str
    value: str | None = None
    source: str = ""
    note: str | None = None
    insert_after: str | None = None
    value_items: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.strip():
            raise SpecFillError(f"a fill needs a non-empty path, got {self.path!r}")
        if "\n" in self.path:
            raise SpecFillError(f"a fill's path must be single-line, got {self.path!r}")
        if (self.value is None) == (self.value_items is None):
            raise SpecFillError(
                "a fill carries exactly one of value (a string scalar) and value_items (an inline "
                f"list of strings), got value={self.value!r} value_items={self.value_items!r}"
            )
        if self.value is not None:
            if not isinstance(self.value, str) or not self.value.strip():
                raise SpecFillError(f"a fill needs a non-empty value, got {self.value!r}")
            if "\n" in self.value:
                raise SpecFillError(f"a fill's value must be single-line, got {self.value!r}")
        else:
            items = self.value_items
            if items is None:  # pragma: no cover - the xor check above refuses this
                raise SpecFillError("a fill's value_items must not be None here")
            if len(items) == 0:
                raise SpecFillError("a fill's value_items must not be empty")
            for item in items:
                if not isinstance(item, str) or not item.strip():
                    raise SpecFillError(f"a value_items entry must be a non-empty string: {item!r}")
                if "\n" in item:
                    raise SpecFillError(f"a value_items entry must be single-line: {item!r}")
        if not isinstance(self.source, str) or not self.source.strip():
            raise SpecFillError(f"a fill needs a non-empty source, got {self.source!r}")
        if "\n" in self.source:
            raise SpecFillError(f"a fill's source must be single-line, got {self.source!r}")
        if self.note is not None:
            if not isinstance(self.note, str) or not self.note.strip():
                raise SpecFillError(
                    f"a fill's note must be non-empty when given, got {self.note!r}"
                )
            if "\n" in self.note:
                raise SpecFillError(f"a fill's note must be single-line, got {self.note!r}")


@dataclass(frozen=True, slots=True)
class _Node:
    """One scanned key line: its path, indentation, span and whether it is a leaf."""

    path: str
    key: str
    indent: int
    key_line: int
    body_end: int
    span_end: int
    is_leaf: bool


def _render_line(indent: int, key: str, raw: str) -> str:
    return f"{' ' * indent}{key}: {json.dumps(raw, ensure_ascii=True)}"


def render_block(
    *,
    indent: int,
    key: str,
    value: str | None = None,
    value_items: tuple[str, ...] | None = None,
    source: str,
    note: str | None,
) -> list[str]:
    """The rendered key line + body of one leaf (a quoted value/list and source/note)."""
    lines = [f"{' ' * indent}{key}:"]
    if value_items is not None:
        rendered = ", ".join(json.dumps(item, ensure_ascii=True) for item in value_items)
        lines.append(f"{' ' * (indent + 2)}value: [{rendered}]")
    elif value is not None:
        lines.append(_render_line(indent + 2, "value", value))
    else:  # pragma: no cover - LeafFill refuses this before the renderer runs
        raise SpecFillError("a fill carries exactly one of value and value_items")
    lines.append(_render_line(indent + 2, "source", source))
    if note is not None:
        lines.append(_render_line(indent + 2, "note", note))
    return lines


def _split_lines(text: str) -> list[str]:
    if "\r" in text:
        raise SpecFillError(
            "the spec text carries a carriage return; the frozen file is LF-only and a CRLF "
            "splice is refused rather than guessed"
        )
    if "\t" in text:
        raise SpecFillError("the spec text carries a tab; the scanner splices spaces only")
    return text.split("\n")


def _scan(lines: Sequence[str]) -> Mapping[str, _Node]:
    """Map every dotted path to its node (the file's uniform two-space style verified).

    Raises:
        SpecFillError: a non-key line inside a mapping, an odd indent, an indented key without a
            parent, a duplicate path, or a child that is not exactly one level deeper.
    """
    nodes: dict[str, _Node] = {}
    children: dict[str, list[str]] = {}
    order: list[tuple[int, int, str]] = []  # (line index, indent, path), in file order
    stack: list[tuple[int, str]] = []  # (indent, path)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _KEY_RE.match(line)
        if match is None:
            raise SpecFillError(
                f"line {index + 1} is not a key line: {line!r}; an unsplicable shape is refused"
            )
        indent = len(match.group("indent"))
        if indent % 2 != 0:
            raise SpecFillError(
                f"line {index + 1} has an odd indent ({indent}); the spec is 2-space"
            )
        key = match.group("key")
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if indent > 0 and not stack:
            raise SpecFillError(f"line {index + 1} is indented with no parent: {line!r}")
        if stack and indent != stack[-1][0] + 2:
            raise SpecFillError(
                f"line {index + 1}: a child of {stack[-1][1]!r} at indent {indent}, not "
                f"{stack[-1][0] + 2}; the spec indents one level by exactly two spaces"
            )
        path = f"{stack[-1][1]}.{key}" if stack else key
        if path in nodes:
            raise SpecFillError(f"duplicate path {path!r} (line {index + 1})")
        if stack:
            children.setdefault(stack[-1][1], []).append(path)
        stack.append((indent, path))
        order.append((index, indent, path))
        nodes[path] = _Node(
            path=path,
            key=key,
            indent=indent,
            key_line=index,
            body_end=index + 1,
            span_end=len(lines),
            is_leaf=False,
        )
    # a node's body ends at its last child's body; its span ends at the next key line with an
    # indent at or above its own (else the end of the file)
    body_end: dict[str, int] = {path: line + 1 for line, _, path in order}
    for _, _, path in reversed(order):
        if children.get(path):
            body_end[path] = body_end[children[path][-1]]
    for position, (index, indent, path) in enumerate(order):
        span_end = len(lines)
        for later_index, later_indent, _ in order[position + 1 :]:
            if later_indent <= indent:
                span_end = later_index
                break
        child_keys = {nodes[child].key for child in children.get(path, [])}
        is_leaf = (
            bool(child_keys) and child_keys <= LEAF_CHILD_KEYS and bool(child_keys & _LEAF_KEYS)
        )
        nodes[path] = _Node(
            path=path,
            key=nodes[path].key,
            indent=indent,
            key_line=index,
            body_end=body_end[path],
            span_end=span_end,
            is_leaf=is_leaf,
        )
    return nodes


def leaf_paths(text: str) -> tuple[str, ...]:
    """Every leaf path of a spec text, in file order."""
    nodes = _scan(_split_lines(text))
    ordered = sorted(nodes.values(), key=lambda node: node.key_line)
    return tuple(node.path for node in ordered if node.is_leaf)


def leaf_bodies(text: str) -> Mapping[str, tuple[str, ...]]:
    """Every leaf's body lines (the lines after its key line), keyed by dotted path.

    This is what a replacement rewrites; the byte-preservation property is that every path not in
    a fill set keeps its body lines verbatim (the tests assert exactly that).
    """
    lines = _split_lines(text)
    nodes = _scan(lines)
    return {
        path: tuple(lines[node.key_line + 1 : node.body_end])
        for path, node in nodes.items()
        if node.is_leaf
    }


def leaf_spans(text: str) -> Mapping[str, tuple[int, int]]:
    """Every leaf's line range: ``(key_line, body_end)`` — the key line plus the body lines.

    The half-open range is the exact text a replacement rewrites; a caller can list the lines
    *outside* every leaf's range (comments, blanks, section keys) and assert they are untouched.
    """
    nodes = _scan(_split_lines(text))
    return {path: (node.key_line, node.body_end) for path, node in nodes.items() if node.is_leaf}


def apply_fills(text: str, fills: Sequence[LeafFill]) -> str:
    """Apply the fills to ``text``; every line outside the edited spans is byte-identical.

    A fill whose path exists replaces that leaf's **body** (the key line is preserved verbatim);
    a fill whose path does not exist inserts a rendered block at the end of its ``insert_after``
    anchor's span.

    Raises:
        SpecFillError: an unsplicable file shape, a fill whose path exists but is not a leaf, a
            missing path without an ``insert_after``, an unknown anchor, two fills for one path, or
            a fill that tries to move an existing leaf.
    """
    lines = _split_lines(text)
    seen: set[str] = set()
    for fill in fills:
        if fill.path in seen:
            raise SpecFillError(f"two fills target {fill.path!r}; the set must be unique")
        seen.add(fill.path)
        nodes = _scan(lines)
        node = nodes.get(fill.path)
        if node is not None:
            if fill.insert_after is not None:
                raise SpecFillError(
                    f"{fill.path!r} already exists: a fill replaces an existing leaf's body and "
                    "never both replaces and inserts"
                )
            if not node.is_leaf:
                raise SpecFillError(
                    f"{fill.path!r} is a section (its children are not leaf keys); a fill writes a "
                    "leaf only"
                )
            body = render_block(
                indent=node.indent,
                key=node.key,
                value=fill.value,
                value_items=fill.value_items,
                source=fill.source,
                note=fill.note,
            )[1:]
            lines[node.key_line + 1 : node.body_end] = body
            continue
        if fill.insert_after is None:
            raise SpecFillError(
                f"{fill.path!r} does not exist in the spec and no insert_after anchor is declared; "
                "a new leaf is only inserted at a declared anchor"
            )
        anchor = nodes.get(fill.insert_after)
        if anchor is None:
            raise SpecFillError(
                f"{fill.path!r}: the insert_after anchor {fill.insert_after!r} is not a path of "
                "this spec"
            )
        key = fill.path.rsplit(".", 1)[-1]
        # appending after a *section* goes one level deeper (inside it); appending after a *leaf*
        # stays at that leaf's own level (the next sibling)
        indent = anchor.indent if anchor.is_leaf else anchor.indent + 2
        block = render_block(
            indent=indent,
            key=key,
            value=fill.value,
            value_items=fill.value_items,
            source=fill.source,
            note=fill.note,
        )
        position = anchor.span_end
        if position == len(lines) and lines and lines[-1] == "":
            position = len(lines) - 1  # keep the file's own trailing newline last
        lines[position:position] = [*block, ""]
    return "\n".join(lines)
