"""Security-type classification from SEC company records (WP8, decision D57; [G p.9]).

[G p.9]: "Use US ordinary common shares ... Exclude ETFs, preferreds, funds and unresolved
multiple-share-class mappings." The SimFin export has no security-type field, so D57 emulates the
CRSP share-code 10/11 custom from the SEC submissions record of the issuer (one JSON per CIK):

* keep an issuer incorporated in a US state, the District of Columbia or a US territory that has
  filed a 10-K (D62: DC and the territories PR, GU, VI, AS, MP count as US);
* exclude an id without a CIK (ETFs and trusts such as SPY and QQQ): ``security_type_etf``;
* exclude closed-end funds and BDCs (SIC 6722, 6726): ``security_type_fund``;
* exclude REITs (SIC 6798): ``security_type_reit`` (a code added by WP8; D57 names the exclusion
  but not the code);
* exclude 20-F and 40-F filers (foreign private issuers, ADRs) and issuers incorporated outside a
  US state: ``security_type_foreign`` (added code, as above);
* an issuer whose record cannot be classified is excluded ``security_type_unresolved``: an unproven
  type is never assumed ordinary (missing is never silently defaulted, [G p.7]).

D62 fallback (a SEC record WITHOUT a state of incorporation): an issuer whose dated filing history
before the decision date shows a 10-K-family annual report is classified by the SEC business
address (``addresses.business.stateOrCountry`` of the same stored submissions JSON): a US state, DC
or a US territory gives ordinary common, a foreign address gives ``security_type_foreign``, a
missing address gives ``security_type_unresolved``. A 20-F/40-F filer is foreign before the address
is looked at (the annual-form test comes first). Every decision that reached the state or address
test records its ``basis`` (``state_of_incorporation`` or ``business_address_fallback``).

LIMITATIONS (D57, recorded in every report): SIC and state of incorporation are the CURRENT
values of the SEC record, not point-in-time values. The 10-K versus 20-F test uses the DATED
filing history: only annual reports filed before the decision date count, using the D9 rule (a
filing of local day D is usable at the close of the first session strictly after D, so the filing
date must be strictly before the decision session).

Pure and deterministic: no I/O (the SEC adapter parses the JSON into :class:`SecProfile`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final

__all__ = [
    "ANNUAL_FORMS_10K",
    "ANNUAL_FORMS_FOREIGN",
    "BASIS_BUSINESS_ADDRESS",
    "BASIS_STATE_OF_INCORPORATION",
    "DETAIL_ANNUAL_FORM_CONFLICT",
    "DETAIL_NO_ANNUAL_REPORT",
    "DETAIL_NO_CIK",
    "DETAIL_SEC_RECORD_UNAVAILABLE",
    "DETAIL_SIC_MISSING",
    "FUND_SIC_CODES",
    "REIT_SIC_CODES",
    "TYPE_ETF",
    "TYPE_EXCLUSION_CODES",
    "TYPE_FOREIGN",
    "TYPE_FUND",
    "TYPE_PREFERRED",
    "TYPE_REIT",
    "TYPE_UNRESOLVED",
    "US_DISTRICT_AND_TERRITORY_CODES",
    "US_JURISDICTION_CODES",
    "US_STATE_CODES",
    "AnnualFiling",
    "SecProfile",
    "SecurityTypeDecision",
    "annual_form_family",
    "classify_security_type",
]

TYPE_ETF: Final = "security_type_etf"
TYPE_PREFERRED: Final = "security_type_preferred"
TYPE_FUND: Final = "security_type_fund"
TYPE_UNRESOLVED: Final = "security_type_unresolved"
#: Added by WP8 (D57 requires the exclusion, gives no code); see specs/wp8_design.md 3.3.
TYPE_REIT: Final = "security_type_reit"
#: Added by WP8 (D57 requires the exclusion, gives no code); see specs/wp8_design.md 3.3.
TYPE_FOREIGN: Final = "security_type_foreign"

#: Every B1 (security type) exclusion code.
TYPE_EXCLUSION_CODES: Final = frozenset(
    {TYPE_ETF, TYPE_PREFERRED, TYPE_FUND, TYPE_UNRESOLVED, TYPE_REIT, TYPE_FOREIGN}
)

#: D57: closed-end funds and BDCs.
FUND_SIC_CODES: Final = frozenset({"6722", "6726"})
#: D57: REITs.
REIT_SIC_CODES: Final = frozenset({"6798"})

#: Annual-report forms of a domestic filer. An amendment (10-K/A) alone is no evidence that the
#: annual report was filed, so it is not listed.
ANNUAL_FORMS_10K: Final = frozenset({"10-K", "10-K405", "10-KT"})
#: D57: 20-F and 40-F filers (foreign private issuers, ADRs).
ANNUAL_FORMS_FOREIGN: Final = frozenset({"20-F", "40-F"})

#: Two-letter codes of the 50 US states (the EDGAR ``stateOfIncorporation`` convention).
US_STATE_CODES: Final = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
        "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
        "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
        "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
        "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)  # fmt: skip
#: D62: the District of Columbia and the US territories count as US (before D62 they were
#: unresolved, spec note A1).
US_DISTRICT_AND_TERRITORY_CODES: Final = frozenset({"DC", "PR", "GU", "VI", "AS", "MP"})
#: Every code that counts as a US location (50 states, DC, US territories; D62).
US_JURISDICTION_CODES: Final = US_STATE_CODES | US_DISTRICT_AND_TERRITORY_CODES

#: D62: the decision rested on the state of incorporation of the SEC record.
BASIS_STATE_OF_INCORPORATION: Final = "state_of_incorporation"
#: D62: the SEC record has no state of incorporation; the business address decided.
BASIS_BUSINESS_ADDRESS: Final = "business_address_fallback"
_BASES: Final = frozenset({BASIS_STATE_OF_INCORPORATION, BASIS_BUSINESS_ADDRESS})

DETAIL_NO_CIK: Final = "no_cik_etf_or_trust"
DETAIL_SEC_RECORD_UNAVAILABLE: Final = "sec_record_unavailable"
DETAIL_NO_ANNUAL_REPORT: Final = "no_annual_report_filed_before_decision_date"
DETAIL_ANNUAL_FORM_CONFLICT: Final = "annual_form_conflict"
DETAIL_SIC_MISSING: Final = "sic_missing"
_DETAIL_FILES_FOREIGN: Final = "files_20f_40f"
_DETAIL_OUTSIDE_US: Final = "incorporated_outside_us_state"
_DETAIL_ADDRESS_OUTSIDE_US: Final = "business_address_outside_us"
_DETAIL_STATE_AND_ADDRESS_MISSING: Final = "state_of_incorporation_and_business_address_missing"
_FAMILY_10K: Final = "10-K"
_FAMILY_FOREIGN: Final = "foreign"


def annual_form_family(form: str) -> str | None:
    """``'10-K'`` or ``'foreign'`` for an annual-report form, else ``None`` (ignored form)."""
    if form in ANNUAL_FORMS_10K:
        return _FAMILY_10K
    if form in ANNUAL_FORMS_FOREIGN:
        return _FAMILY_FOREIGN
    return None


@dataclass(frozen=True)
class AnnualFiling:
    """One annual-report filing: its filing date and its family (``'10-K'`` or ``'foreign'``)."""

    filing_date: date
    family: str

    def __post_init__(self) -> None:
        if self.family not in (_FAMILY_10K, _FAMILY_FOREIGN):
            raise ValueError(f"unknown annual-form family {self.family!r}")


@dataclass(frozen=True)
class SecProfile:
    """What the classifier reads of one SEC submissions record.

    ``sic``, ``state_of_incorporation`` and ``business_state_or_country`` (``addresses.business.
    stateOrCountry``, the D62 fallback) are the CURRENT SEC values (not point in time).
    ``annual_filings`` is the dated history (every shard merged), sorted by date.
    """

    cik: int
    sic: str | None
    state_of_incorporation: str | None
    annual_filings: tuple[AnnualFiling, ...]
    business_state_or_country: str | None = None

    def __post_init__(self) -> None:
        if self.cik < 1:
            raise ValueError("cik must be a positive integer")
        ordered = tuple(sorted(self.annual_filings, key=lambda f: (f.filing_date, f.family)))
        if ordered != self.annual_filings:
            raise ValueError("annual_filings must be sorted by (filing_date, family)")


@dataclass(frozen=True)
class SecurityTypeDecision:
    """``code is None`` means ordinary common (kept); otherwise the B1 exclusion code.

    ``basis`` (D62) is ``state_of_incorporation`` or ``business_address_fallback`` when the decision
    reached the state / address test, else ``None`` (decided earlier by CIK, SIC or filing history).
    """

    code: str | None
    detail: str | None
    basis: str | None = None

    def __post_init__(self) -> None:
        if self.code is not None and self.code not in TYPE_EXCLUSION_CODES:
            raise ValueError(f"unknown security-type code {self.code!r}")
        if self.basis is not None and self.basis not in _BASES:
            raise ValueError(f"unknown classification basis {self.basis!r}")

    @property
    def is_ordinary_common(self) -> bool:
        """True if no exclusion applies."""
        return self.code is None


def _normalized_sic(sic: str | None) -> str | None:
    if sic is None:
        return None
    text = sic.strip()
    return text if text.isdigit() else None


def _latest_annual_before(
    filings: tuple[AnnualFiling, ...], decision_date: date
) -> tuple[AnnualFiling, ...]:
    """Annual filings on the latest filing date strictly before ``decision_date`` (D9)."""
    latest: date | None = None
    for filing in reversed(filings):
        if filing.filing_date < decision_date:
            latest = filing.filing_date
            break
    if latest is None:
        return ()
    return tuple(f for f in filings if f.filing_date == latest)


def classify_security_type(
    cik: int | None, profile: SecProfile | None, decision_date: date
) -> SecurityTypeDecision:
    """Classify one id at ``decision_date`` (first matching rule wins).

    Args:
        cik: the SimFin CIK of the id (``None`` when the export has none; a value below 1 is
            the vendor's placeholder and counts as none).
        profile: the parsed SEC record of that CIK (``None`` when it could not be fetched or
            parsed).
        decision_date: the decision session ``d``; only annual reports filed strictly before it
            are used (D9).
    """
    if cik is None or cik < 1:
        # a CIK of 0 is a vendor placeholder (the export has one such row), never a real CIK
        return SecurityTypeDecision(TYPE_ETF, DETAIL_NO_CIK)
    if profile is None:
        return SecurityTypeDecision(TYPE_UNRESOLVED, DETAIL_SEC_RECORD_UNAVAILABLE)
    if profile.cik != cik:
        raise ValueError("the SEC profile belongs to a different CIK")
    sic = _normalized_sic(profile.sic)
    if sic in FUND_SIC_CODES:
        return SecurityTypeDecision(TYPE_FUND, f"sic_{sic}")
    if sic in REIT_SIC_CODES:
        return SecurityTypeDecision(TYPE_REIT, f"sic_{sic}")
    latest = _latest_annual_before(profile.annual_filings, decision_date)
    if not latest:
        return SecurityTypeDecision(TYPE_UNRESOLVED, DETAIL_NO_ANNUAL_REPORT)
    families = {f.family for f in latest}
    if len(families) > 1:
        return SecurityTypeDecision(TYPE_UNRESOLVED, DETAIL_ANNUAL_FORM_CONFLICT)
    if families == {_FAMILY_FOREIGN}:
        return SecurityTypeDecision(TYPE_FOREIGN, _DETAIL_FILES_FOREIGN)
    state = (profile.state_of_incorporation or "").strip().upper()
    if state:
        basis = BASIS_STATE_OF_INCORPORATION
        if state not in US_JURISDICTION_CODES:
            return SecurityTypeDecision(TYPE_FOREIGN, _DETAIL_OUTSIDE_US, basis)
    else:
        # D62 fallback: a 10-K-family filer (established above) without a state of incorporation
        basis = BASIS_BUSINESS_ADDRESS
        address = (profile.business_state_or_country or "").strip().upper()
        if not address:
            return SecurityTypeDecision(TYPE_UNRESOLVED, _DETAIL_STATE_AND_ADDRESS_MISSING, basis)
        if address not in US_JURISDICTION_CODES:
            return SecurityTypeDecision(TYPE_FOREIGN, _DETAIL_ADDRESS_OUTSIDE_US, basis)
    if sic is None:
        return SecurityTypeDecision(TYPE_UNRESOLVED, DETAIL_SIC_MISSING, basis)
    return SecurityTypeDecision(None, None, basis)
