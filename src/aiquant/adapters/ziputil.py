"""Safe in-memory ZIP member reading shared by the French and JKP adapters.

Members are never extracted to disk. The declared and the actual uncompressed size are capped
(engineering guard against a decompression bomb, not a research threshold), and every ZIP-level
failure (bad archive, corrupt deflate stream, unsupported or encrypted member, non-UTF-8 text)
becomes :class:`ParseError` (reason code ``schema_error``).
"""

from __future__ import annotations

import io
import zipfile
import zlib
from typing import Final

from aiquant.adapters.errors import ParseError

__all__ = ["MAX_UNCOMPRESSED_BYTES", "read_single_member_text"]

# Engineering guard against a decompression bomb (real files are at most about 0.5 MB).
MAX_UNCOMPRESSED_BYTES: Final = 64 * 1024 * 1024


def read_single_member_text(
    zip_bytes: bytes,
    expected_member: str,
    label: str,
    max_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> str:
    """The UTF-8 text of the only member of a ZIP, which must be named ``expected_member``.

    Raises:
        ParseError: not a ZIP, several members, wrong or path-like member name, declared or
            actual size above ``max_bytes``, corrupt or unsupported compression,
            or text that is not valid UTF-8.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            infos = archive.infolist()
            if len(infos) != 1:
                raise ParseError(
                    f"{label}: expected exactly one member {expected_member!r}, found "
                    f"{[i.filename for i in infos]}"
                )
            info = infos[0]
            name = info.filename
            if name != expected_member or "/" in name or "\\" in name or ".." in name:
                raise ParseError(
                    f"{label}: unexpected member name {name!r}; expected exactly one member "
                    f"{expected_member!r}, found {[i.filename for i in infos]}"
                )
            if info.file_size > max_bytes:
                raise ParseError(f"{label}: member declares {info.file_size} bytes, too large")
            with archive.open(info) as member:
                raw = member.read(max_bytes + 1)
    except zipfile.BadZipFile:
        raise ParseError(f"{label}: not a ZIP archive") from None
    except zlib.error:
        raise ParseError(f"{label}: corrupt compressed data") from None
    except (NotImplementedError, RuntimeError):
        raise ParseError(f"{label}: unsupported or encrypted ZIP member") from None
    if len(raw) > max_bytes:
        raise ParseError(f"{label}: member exceeds {max_bytes} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ParseError(f"{label}: member is not valid UTF-8/ASCII text") from None
