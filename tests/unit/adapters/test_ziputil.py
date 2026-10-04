"""Shared ZIP member reader: size cap, member checks, and mapping of ZIP-level failures."""

from __future__ import annotations

import io
import zipfile
import zlib

import pytest

from aiquant.adapters import ziputil
from aiquant.adapters.errors import ParseError
from aiquant.adapters.ziputil import MAX_UNCOMPRESSED_BYTES, read_single_member_text


def _zip(member: str, data: bytes, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as archive:
        archive.writestr(member, data)
    return buffer.getvalue()


def test_the_cap_is_64_mib() -> None:
    assert MAX_UNCOMPRESSED_BYTES == 64 * 1024 * 1024


def test_reads_the_only_member_text() -> None:
    assert read_single_member_text(_zip("a.csv", b"x,y\n"), "a.csv", "label") == "x,y\n"


def test_member_above_the_default_cap_is_refused_from_its_declared_size() -> None:
    payload = _zip("a.csv", b"\0" * (MAX_UNCOMPRESSED_BYTES + 1))  # deflates to about 64 KiB
    assert len(payload) < 1024 * 1024
    with pytest.raises(ParseError, match="too large"):
        read_single_member_text(payload, "a.csv", "label")


def test_member_at_the_cap_is_accepted() -> None:
    assert read_single_member_text(_zip("a.csv", b"abcd"), "a.csv", "label", max_bytes=4) == "abcd"
    with pytest.raises(ParseError, match="too large"):
        read_single_member_text(_zip("a.csv", b"abcde"), "a.csv", "label", max_bytes=4)


def test_corrupt_deflate_stream_raises_zlib_error_internally_and_parse_error_outside() -> None:
    member = "a.csv"
    good = _zip(member, b"hello world, hello world, hello world\n" * 20)
    start = 30 + len(member)
    corrupt = good[:start] + b"\xff" * 12 + good[start + 12 :]
    # the raw failure that must not escape the adapters
    with pytest.raises(zlib.error), zipfile.ZipFile(io.BytesIO(corrupt)) as archive:
        archive.read(member)
    with pytest.raises(ParseError, match="corrupt compressed data"):
        read_single_member_text(corrupt, member, "label")


@pytest.mark.parametrize("payload", [b"", b"not a zip", b"PK\x03\x04truncated"])
def test_bad_archives_become_parse_error(payload: bytes) -> None:
    with pytest.raises(ParseError, match="not a ZIP"):
        read_single_member_text(payload, "a.csv", "label")


def test_unsupported_compression_method_becomes_parse_error() -> None:
    raw = bytearray(_zip("a.csv", b"abc", zipfile.ZIP_STORED))
    # the method is a 2-byte field at offset 8 of the local header and 10 of the central entry
    raw[8:10] = (99).to_bytes(2, "little")
    central = raw.rfind(b"PK\x01\x02")
    raw[central + 10 : central + 12] = (99).to_bytes(2, "little")
    with pytest.raises(ParseError, match="unsupported"):
        read_single_member_text(bytes(raw), "a.csv", "label")


def test_member_name_and_count_and_text_checks() -> None:
    with pytest.raises(ParseError, match="unexpected member name"):
        read_single_member_text(_zip("b.csv", b"x"), "a.csv", "label")
    with pytest.raises(ParseError, match="exactly one member"):
        read_single_member_text(_zip("b.csv", b"x"), "a.csv", "label")
    two = io.BytesIO()
    with zipfile.ZipFile(two, "w") as archive:
        archive.writestr("a.csv", "x")
        archive.writestr("b.csv", "y")
    with pytest.raises(ParseError, match="exactly one member"):
        read_single_member_text(two.getvalue(), "a.csv", "label")
    with pytest.raises(ParseError, match="UTF-8"):
        read_single_member_text(_zip("a.csv", b"\xff\xfe\x00"), "a.csv", "label")


def test_module_never_extracts_to_disk() -> None:
    source = ziputil.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert ".extract(" not in text
    assert ".extractall(" not in text
