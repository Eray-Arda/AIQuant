"""Exception types shared by the data adapters (WP5; reused by WP4/WP6).

Design: ``specs/wp5_design.md`` sections 3 and 7. Every failure raises; nothing is swallowed.
"""

from __future__ import annotations


class AdapterError(Exception):
    """Base class of all adapter failures."""


class ParseError(AdapterError, ValueError):
    """A downloaded file does not have the layout the parser was written for.

    Reason code for any value affected: ``schema_error`` [G p.7].
    """


class DiscoveryError(AdapterError):
    """A link or identifier that must be discovered from a vendor page could not be found."""


class NotPubliclyAvailableError(AdapterError):
    """The requested data needs credentials or is not publicly downloadable.

    Raised instead of fabricating a URL or silently substituting other data.
    """


class UnitsError(AdapterError, ValueError):
    """A percent/decimal conversion would be applied twice or to a non-percent value [G p.12]."""


class ConventionError(AdapterError, ValueError):
    """A factor-convention rule would be violated (for example RF subtracted a second time)."""


class QuarantinedBlockError(AdapterError):
    """A block with an unresolved upstream layout defect was read by name without an explicit
    ``allow_quarantined=True`` (its header-to-field mapping is unknown, so no named access)."""


class PinMismatchError(AdapterError):
    """A downloaded or discovered item differs from the identifier or digest pinned in the adapter
    (a new vendor revision is a new decision, never a silent refresh)."""


class VendorChecksumMismatchError(AdapterError):
    """The vendor's published checksum file disagrees with the bytes the vendor served.

    Distinct from ``aiquant.storage.errors.ChecksumMismatchError``, which compares stored bytes
    with the bytes the registry recorded. Raised when a ``.CHECKSUM`` sidecar names another file
    or carries a different SHA-256, so the download is never accepted as good data.
    """
