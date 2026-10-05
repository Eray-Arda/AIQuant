"""D57 security-type classification: every rule, the D9 date boundary, the unresolved defaults."""

from __future__ import annotations

from datetime import date

import pytest

from aiquant.calendar import nyse
from aiquant.equity.security_types import (
    BASIS_BUSINESS_ADDRESS,
    BASIS_STATE_OF_INCORPORATION,
    TYPE_ETF,
    TYPE_EXCLUSION_CODES,
    TYPE_FOREIGN,
    TYPE_FUND,
    TYPE_REIT,
    TYPE_UNRESOLVED,
    US_DISTRICT_AND_TERRITORY_CODES,
    US_JURISDICTION_CODES,
    US_STATE_CODES,
    AnnualFiling,
    SecProfile,
    SecurityTypeDecision,
    annual_form_family,
    classify_security_type,
)
from aiquant.pit.model import filing_date_availability

D = date(2024, 2, 29)
CIK = 999001


def profile(
    *,
    sic: str | None = "3990",
    state: str | None = "DE",
    filings: tuple[AnnualFiling, ...] = (AnnualFiling(date(2023, 2, 20), "10-K"),),
    cik: int = CIK,
    business: str | None = None,
) -> SecProfile:
    return SecProfile(
        cik=cik,
        sic=sic,
        state_of_incorporation=state,
        annual_filings=filings,
        business_state_or_country=business,
    )


def classify(p: SecProfile | None, d: date = D, cik: int | None = CIK) -> SecurityTypeDecision:
    return classify_security_type(cik, p, d)


def test_ordinary_common_is_kept() -> None:
    decision = classify(profile())
    assert decision.code is None
    assert decision.is_ordinary_common


@pytest.mark.parametrize("cik", [None, 0, -5])
def test_no_cik_is_etf_or_trust(cik: int | None) -> None:
    decision = classify_security_type(cik, None, D)
    assert decision.code == TYPE_ETF
    assert decision.detail == "no_cik_etf_or_trust"


def test_missing_sec_record_is_unresolved_never_ordinary() -> None:
    decision = classify(None)
    assert decision.code == TYPE_UNRESOLVED
    assert decision.detail == "sec_record_unavailable"


def test_profile_for_another_cik_is_rejected() -> None:
    with pytest.raises(ValueError, match="different CIK"):
        classify(profile(cik=5))


@pytest.mark.parametrize(
    ("sic", "code"), [("6722", TYPE_FUND), ("6726", TYPE_FUND), ("6798", TYPE_REIT)]
)
def test_fund_and_reit_sic_codes(sic: str, code: str) -> None:
    assert classify(profile(sic=sic)).code == code
    assert classify(profile(sic=f" {sic} ")).code == code  # whitespace is not a different code


def test_sic_is_checked_before_the_filing_history() -> None:
    assert classify(profile(sic="6798", filings=())).code == TYPE_REIT


def test_twenty_f_filer_is_foreign() -> None:
    decision = classify(profile(filings=(AnnualFiling(date(2023, 4, 1), "foreign"),)))
    assert (decision.code, decision.detail) == (TYPE_FOREIGN, "files_20f_40f")


def test_no_annual_report_before_the_date_is_unresolved() -> None:
    assert classify(profile(filings=())).detail == "no_annual_report_filed_before_decision_date"
    late = (AnnualFiling(date(2024, 3, 5), "10-K"),)
    assert classify(profile(filings=late)).code == TYPE_UNRESOLVED


def test_filing_on_the_decision_date_is_not_yet_usable_d9() -> None:
    on_day = (AnnualFiling(D, "10-K"),)
    day_before = (AnnualFiling(date(2024, 2, 28), "10-K"),)
    assert classify(profile(filings=on_day)).code == TYPE_UNRESOLVED
    assert classify(profile(filings=day_before)).code is None


def test_strict_before_rule_equals_the_d9_availability_rule() -> None:
    close = nyse.session_close_utc(D)
    for offset in range(-6, 3):
        filing = date.fromordinal(D.toordinal() + offset)
        usable_by_d9 = filing_date_availability(filing) <= close
        assert usable_by_d9 == (filing < D), filing


def test_the_latest_annual_form_before_the_date_decides_switches() -> None:
    switched_to_10k = (
        AnnualFiling(date(2021, 3, 1), "foreign"),
        AnnualFiling(date(2023, 3, 1), "10-K"),
    )
    assert classify(profile(filings=switched_to_10k)).code is None
    assert classify(profile(filings=switched_to_10k), date(2022, 6, 30)).code == TYPE_FOREIGN
    switched_to_20f = (
        AnnualFiling(date(2019, 3, 1), "10-K"),
        AnnualFiling(date(2023, 3, 1), "foreign"),
    )
    assert classify(profile(filings=switched_to_20f)).code == TYPE_FOREIGN
    assert classify(profile(filings=switched_to_20f), date(2022, 6, 30)).code is None


def test_same_day_conflicting_annual_forms_are_unresolved() -> None:
    both = (AnnualFiling(date(2023, 3, 1), "10-K"), AnnualFiling(date(2023, 3, 1), "foreign"))
    decision = classify(profile(filings=both))
    assert (decision.code, decision.detail) == (TYPE_UNRESOLVED, "annual_form_conflict")


@pytest.mark.parametrize(
    ("state", "code", "detail"),
    [
        ("DE", None, None),
        ("ny", None, None),
        ("E9", TYPE_FOREIGN, "incorporated_outside_us_state"),  # Cayman Islands
        ("A1", TYPE_FOREIGN, "incorporated_outside_us_state"),
    ],
)
def test_state_of_incorporation(state: str | None, code: str | None, detail: str | None) -> None:
    decision = classify(profile(state=state))
    assert (decision.code, decision.detail) == (code, detail)
    assert decision.basis == BASIS_STATE_OF_INCORPORATION


@pytest.mark.parametrize("state", ["DC", "dc", "PR", "GU", "VI", "AS", "MP"])
def test_dc_and_us_territories_count_as_us_for_the_incorporation_test_d62(state: str) -> None:
    decision = classify(profile(state=state))
    assert (decision.code, decision.detail) == (None, None)
    assert decision.basis == BASIS_STATE_OF_INCORPORATION
    assert state.upper() in US_DISTRICT_AND_TERRITORY_CODES


def test_us_jurisdictions_are_states_dc_and_territories() -> None:
    assert US_STATE_CODES | {"DC", "PR", "GU", "VI", "AS", "MP"} == US_JURISDICTION_CODES
    assert len(US_JURISDICTION_CODES) == 56


def test_incorporation_outside_the_us_is_not_rescued_by_a_us_address() -> None:
    decision = classify(profile(state="E9", business="NY"))
    assert (decision.code, decision.basis) == (TYPE_FOREIGN, BASIS_STATE_OF_INCORPORATION)


# ------------------------------------------------------------------ D62 business-address fallback
@pytest.mark.parametrize("state", [None, "", "  "])
@pytest.mark.parametrize("business", ["CA", "ny", "DC", "PR", "GU", "VI", "AS", "MP"])
def test_fallback_us_business_address_is_ordinary_common(state: str | None, business: str) -> None:
    decision = classify(profile(state=state, business=business))
    assert (decision.code, decision.detail) == (None, None)
    assert decision.basis == BASIS_BUSINESS_ADDRESS


@pytest.mark.parametrize("business", ["D0", "E9", "A1", "X1", "ZZ"])  # Bermuda, Cayman, ...
def test_fallback_foreign_business_address_is_foreign(business: str) -> None:
    decision = classify(profile(state=None, business=business))
    assert (decision.code, decision.detail) == (TYPE_FOREIGN, "business_address_outside_us")
    assert decision.basis == BASIS_BUSINESS_ADDRESS


@pytest.mark.parametrize("business", [None, "", "   "])
def test_fallback_missing_business_address_is_unresolved(business: str | None) -> None:
    decision = classify(profile(state=None, business=business))
    assert (decision.code, decision.detail) == (
        TYPE_UNRESOLVED,
        "state_of_incorporation_and_business_address_missing",
    )
    assert decision.basis == BASIS_BUSINESS_ADDRESS


def test_fallback_needs_a_10k_family_annual_report_before_the_date() -> None:
    # no annual report at all, or only one dated on/after d: unresolved whatever the address says
    assert classify(profile(state=None, business="NY", filings=())).code == TYPE_UNRESOLVED
    late = (AnnualFiling(D, "10-K"),)
    decision = classify(profile(state=None, business="NY", filings=late))
    assert (decision.code, decision.detail) == (
        TYPE_UNRESOLVED,
        "no_annual_report_filed_before_decision_date",
    )
    assert decision.basis is None  # decided before the state / address test


def test_fallback_20f_precedence_over_a_us_business_address() -> None:
    foreign_filer = (AnnualFiling(date(2023, 4, 1), "foreign"),)
    decision = classify(profile(state=None, business="NY", filings=foreign_filer))
    assert (decision.code, decision.detail) == (TYPE_FOREIGN, "files_20f_40f")
    assert decision.basis is None


def test_fallback_uses_the_latest_annual_form_before_the_date() -> None:
    switched_to_10k = (
        AnnualFiling(date(2021, 3, 1), "foreign"),
        AnnualFiling(date(2023, 3, 1), "10-K"),
    )
    p = profile(state=None, business="TX", filings=switched_to_10k)
    assert classify(p).code is None
    assert classify(p, date(2022, 6, 30)).code == TYPE_FOREIGN


def test_fallback_same_day_conflict_stays_unresolved() -> None:
    both = (AnnualFiling(date(2023, 3, 1), "10-K"), AnnualFiling(date(2023, 3, 1), "foreign"))
    decision = classify(profile(state=None, business="NY", filings=both))
    assert (decision.code, decision.detail) == (TYPE_UNRESOLVED, "annual_form_conflict")


def test_fallback_keeps_the_fund_reit_and_sic_rules() -> None:
    assert classify(profile(state=None, business="NY", sic="6798")).code == TYPE_REIT
    assert classify(profile(state=None, business="NY", sic="6726")).code == TYPE_FUND
    missing_sic = classify(profile(state=None, business="NY", sic=None))
    assert (missing_sic.code, missing_sic.detail) == (TYPE_UNRESOLVED, "sic_missing")
    assert missing_sic.basis == BASIS_BUSINESS_ADDRESS


def test_decisions_before_the_state_test_record_no_basis() -> None:
    assert classify_security_type(None, None, D).basis is None
    assert classify(None).basis is None
    assert classify(profile(sic="6798")).basis is None


@pytest.mark.parametrize("sic", [None, "", "abc"])
def test_missing_sic_cannot_prove_ordinary(sic: str | None) -> None:
    decision = classify(profile(sic=sic))
    assert (decision.code, decision.detail) == (TYPE_UNRESOLVED, "sic_missing")


def test_clear_foreign_filer_keeps_its_code_even_without_sic() -> None:
    decision = classify(profile(sic=None, filings=(AnnualFiling(date(2023, 4, 1), "foreign"),)))
    assert decision.code == TYPE_FOREIGN


def test_us_states_are_fifty() -> None:
    assert len(US_STATE_CODES) == 50
    assert "DC" not in US_STATE_CODES  # DC is a US jurisdiction (D62) but not one of the 50 states


def test_annual_form_family_and_dataclass_guards() -> None:
    assert annual_form_family("10-K") == "10-K"
    assert annual_form_family("10-K405") == "10-K"
    assert annual_form_family("10-KT") == "10-K"
    assert annual_form_family("20-F") == "foreign"
    assert annual_form_family("40-F") == "foreign"
    assert annual_form_family("10-K/A") is None
    assert annual_form_family("8-K") is None
    with pytest.raises(ValueError, match="family"):
        AnnualFiling(D, "10-Q")
    with pytest.raises(ValueError, match="positive"):
        SecProfile(0, "1", "DE", ())
    unsorted = (AnnualFiling(date(2023, 1, 1), "10-K"), AnnualFiling(date(2022, 1, 1), "10-K"))
    with pytest.raises(ValueError, match="sorted"):
        SecProfile(1, "1", "DE", unsorted)
    with pytest.raises(ValueError, match="unknown"):
        SecurityTypeDecision("security_type_bogus", None)
    with pytest.raises(ValueError, match="basis"):
        SecurityTypeDecision(None, None, "guess")
    assert TYPE_REIT in TYPE_EXCLUSION_CODES
