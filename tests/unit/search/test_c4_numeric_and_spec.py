"""C4 unit: the arithmetic helpers and the frozen-value reader (their guards and exactness rules).

``numeric.py`` is the shared tower of every statistic in the sub-package: exact when the inputs are
exact, float when they are not, ``None`` (never a NaN) when a quantity is undefined, and a typed
error when an argument is impossible. ``spec.py`` is the only file that reads anything: it reads the
frozen leaves and refuses a leaf of the wrong shape rather than coercing it (a silently coerced
threshold would be an invented number).
"""

from __future__ import annotations

import copy
import math
from fractions import Fraction

import pytest

from aiquant.search.spec import SearchSpec, load_search_spec
from aiquant.search.stats import load_c4_parameters, numeric
from aiquant.search.stats.psr_dsr import PhiInv
from aiquant.search.stats.spec import C4Parameters

EXACT = (Fraction(1, 2), Fraction(1, 4), Fraction(1, 4))
FLOAT = (0.5, 0.25, 0.25)


def test_the_tower_stays_exact_when_the_values_are() -> None:
    """An exact sequence stays rational through sum, mean, deviation and autocorrelation."""
    assert numeric.total(EXACT) == Fraction(1)
    assert isinstance(numeric.total(EXACT), Fraction)
    assert numeric.mean(EXACT) == Fraction(1, 3)
    assert isinstance(numeric.mean(EXACT), Fraction)
    # exact by hand: m2 = 1/72, m3 = 1/864, m4 = 1/3456, so g3 = 1/sqrt(2) and g4 = 3/2
    assert numeric.skewness_g3(EXACT) == pytest.approx(1 / math.sqrt(2), abs=1e-12)
    assert numeric.kurtosis_g4(EXACT) == pytest.approx(1.5, abs=1e-12)
    assert numeric.population_std(EXACT) == pytest.approx(math.sqrt(1 / 72), abs=1e-15)
    assert numeric.sample_std(EXACT) == pytest.approx(math.sqrt(1 / 48), abs=1e-15)
    assert isinstance(numeric.lag1_autocorrelation(EXACT), Fraction)
    # (1, 2, 3, 4): numerator 5/4, denominator 5
    assert numeric.lag1_autocorrelation(
        (Fraction(1), Fraction(2), Fraction(3), Fraction(4))
    ) == Fraction(1, 4)


def test_a_float_anywhere_selects_the_float_path() -> None:
    """Mixing exact and measured values never produces a half-exact result."""
    mixed = (0.5, Fraction(1, 4), Fraction(1, 4))
    assert isinstance(numeric.total(mixed), float)
    assert numeric.total(mixed) == pytest.approx(1.0)
    assert isinstance(numeric.mean(FLOAT), float)
    assert numeric.mean(FLOAT) == pytest.approx(1 / 3)
    assert numeric.lag1_autocorrelation(FLOAT) == pytest.approx(-1 / 6, abs=1e-12)
    assert numeric.lag1_autocorrelation((1.0, 2.0)) == 0.0


def test_the_degenerate_inputs_raise_or_return_none_and_never_nan() -> None:
    """Every degenerate input is an error or ``None``; no helper invents zero or NaN."""
    for call in (
        lambda: numeric.mean(()),
        lambda: numeric.population_std(()),
        lambda: numeric.sample_std((1.0,)),
        lambda: numeric.skewness_g3(()),
        lambda: numeric.kurtosis_g4(()),
        lambda: numeric.pearson_correlation((), ()),
        lambda: numeric.pearson_correlation((1.0,), (1.0, 2.0)),
        lambda: numeric.percentile_index(Fraction(1, 2), 0),
        lambda: numeric.percentile_index(Fraction(3, 2), 4),
        lambda: numeric.percentile_index(Fraction(-1, 2), 4),
        lambda: numeric.quantile((), Fraction(1, 2)),
    ):
        with pytest.raises(numeric.StatisticInputError):
            call()
    constant = (Fraction(2),) * 5
    with pytest.raises(numeric.StatisticInputError):
        numeric.skewness_g3(constant)
    with pytest.raises(numeric.StatisticInputError):
        numeric.kurtosis_g4(constant)
    assert numeric.lag1_autocorrelation(constant) == Fraction(0)
    assert numeric.pearson_correlation(constant, (1.0, 2.0, 3.0, 4.0, 5.0)) is None
    assert numeric.has_zero_variance(()) is True
    assert numeric.has_zero_variance(constant) is True
    # an underflowed float variance is treated as zero variance: the statistic then refuses
    # rather than dividing by a quantity that computed to 0.0
    assert numeric.has_zero_variance((1e-300, 2e-300)) is True
    assert numeric.has_zero_variance(FLOAT) is False


def test_the_quantile_index_is_the_nearest_rank_rule() -> None:
    """``floor(q x n)``, clamped at ``q = 1`` so an index always addresses a stored value."""
    values = tuple(Fraction(index) for index in range(5))
    assert numeric.percentile_index(Fraction(1, 4), 5) == 1
    assert numeric.percentile_index(Fraction(1, 2), 5) == 2
    assert numeric.percentile_index(Fraction(3, 4), 5) == 3
    assert numeric.percentile_index(Fraction(1), 5) == 4
    assert numeric.quantile(values, Fraction(1, 4)) == Fraction(1)
    assert numeric.quantile(values, Fraction(0)) == Fraction(0)


def test_the_finite_check_is_type_aware() -> None:
    """A NaN or an infinity is not an observation; exact values can never be either."""
    assert numeric.is_finite_series(EXACT) is True
    assert numeric.is_finite_series((1.0, 2.0)) is True
    assert numeric.is_finite_series((1.0, float("nan"))) is False
    assert numeric.is_finite_series((1.0, float("inf"))) is False
    assert numeric.is_finite_series(()) is True


def test_the_frozen_reader_reproduces_the_spec_leaves() -> None:
    """Every C4 parameter is a leaf of the spec, read through the C0a loader and hashed with it."""
    parameters = load_c4_parameters()
    assert isinstance(parameters, C4Parameters)
    # C5's re-issues moved the real spec on (today FROZEN_v4); the reader reports the file's own
    # leaf
    spec = load_search_spec("specs/search_spec.yaml")
    assert parameters.spec_status == str(spec.value("metadata.status")) == "FROZEN_v4"
    assert parameters.spec_sha256 == spec.sha256
    assert len(parameters.spec_sha256) == 64
    assert parameters.frozen_values_hash() == f"specs/search_spec.yaml@{parameters.spec_sha256}"
    assert parameters.block_lengths_days == (7, 14, 30)
    assert parameters.diagnostic_repetitions == 1000
    assert parameters.finalist_repetitions == parameters.final_bootstrap_repetitions == 10000
    assert parameters.alpha_one_sided == Fraction(1, 20)
    assert parameters.pbo_half_splits == 70
    assert parameters.pbo_expand_half_splits == 12870
    assert parameters.pbo_warning_gate == Fraction(1, 5)
    assert parameters.cpcv_groups == 6
    assert parameters.cpcv_paths == 5
    assert parameters.clustering_thresholds == (
        Fraction(99, 100),
        Fraction(19, 20),
        Fraction(9, 10),
        Fraction(4, 5),
    )
    assert parameters.pilot_label_horizon_days == 1
    assert parameters.embargo_fraction == Fraction(1, 100)
    assert parameters.embargo_floor_days == 1
    assert parameters.campaign_error_upper_95_max == Fraction(1, 20)
    assert parameters.fresh_null_campaigns_per_design == 100
    assert parameters.decided_per_design is True
    assert parameters.pooled_bound_role.startswith("reported_for_information_only")
    assert parameters.cpcv_stored_per_split == (
        "group_membership",
        "removed_rows",
        "embargo_lengths",
        "training_transformations",
    )
    assert parameters.primary_family_definition.startswith(
        "the_campaigns_unique_evaluated_candidates"
    )


def test_a_leaf_of_the_wrong_shape_refuses_rather_than_coercing() -> None:
    """A missing or wrongly shaped leaf is an error, never a coerced (invented) value."""
    spec = load_search_spec()
    missing = copy.deepcopy(dict(spec.tree))
    del missing["bootstrap"]["finalist_repetitions"]
    with pytest.raises(KeyError):
        C4Parameters.from_search_spec(SearchSpec(tree=missing, sha256=spec.sha256))
    wrong_int = copy.deepcopy(dict(spec.tree))
    wrong_int["bootstrap"]["finalist_repetitions"]["value"] = 1.5
    with pytest.raises(TypeError):
        C4Parameters.from_search_spec(SearchSpec(tree=wrong_int, sha256=spec.sha256))
    wrong_fraction = copy.deepcopy(dict(spec.tree))
    wrong_fraction["pbo"]["warning_gate"]["value"] = True
    with pytest.raises(TypeError):
        C4Parameters.from_search_spec(SearchSpec(tree=wrong_fraction, sha256=spec.sha256))
    wrong_sequence = copy.deepcopy(dict(spec.tree))
    wrong_sequence["bootstrap"]["block_lengths_days"]["value"] = 7
    with pytest.raises(TypeError):
        C4Parameters.from_search_spec(SearchSpec(tree=wrong_sequence, sha256=spec.sha256))
    wrong_text = copy.deepcopy(dict(spec.tree))
    wrong_text["cpcv"]["stored_per_split"]["value"] = [1, 2]
    with pytest.raises(TypeError):
        C4Parameters.from_search_spec(SearchSpec(tree=wrong_text, sha256=spec.sha256))
    wrong_bool = copy.deepcopy(dict(spec.tree))
    wrong_bool["certification"]["decided_per_design"]["value"] = "true"
    with pytest.raises(TypeError):
        C4Parameters.from_search_spec(SearchSpec(tree=wrong_bool, sha256=spec.sha256))


def test_the_type_guards_refuse_a_leaf_of_the_wrong_python_type() -> None:
    """The readers are typed: a bool or a float where an int belongs refuses."""
    from aiquant.search.stats import spec as spec_module

    with pytest.raises(TypeError):
        spec_module._fraction(True, what="probe")
    with pytest.raises(TypeError):
        spec_module._fraction(0.5, what="probe")
    with pytest.raises(TypeError):
        spec_module._int(True, what="probe")
    with pytest.raises(TypeError):
        spec_module._int("1.5", what="probe")
    with pytest.raises(TypeError):
        spec_module._int(1.5, what="probe")
    with pytest.raises(TypeError):
        spec_module._int_tuple("7", what="probe")
    with pytest.raises(TypeError):
        spec_module._fraction_tuple("0.99", what="probe")
    with pytest.raises(TypeError):
        spec_module._text_tuple((1, 2), what="probe")
    with pytest.raises(TypeError):
        spec_module._bool("true", what="probe")
    assert spec_module._int("7", what="probe") == 7
    assert spec_module._fraction("0.20", what="probe") == Fraction(1, 5)


def test_phi_is_the_normal_cdf_and_phi_inv_refuses_outside_the_unit_interval() -> None:
    """The two normal helpers: the CDF is in [0, 1]; an inverse outside (0, 1) is an error."""
    from aiquant.search.stats import Phi

    assert Phi(0.0) == 0.5
    assert 0.0 <= Phi(-40.0) <= 1.0
    assert 0.0 <= Phi(40.0) <= 1.0
    assert PhiInv(0.5) == 0.0
    with pytest.raises(ValueError, match=r"0\.0"):
        PhiInv(0.0)
    with pytest.raises(ValueError, match=r"1\.0"):
        PhiInv(1.0)
