"""The lead-time skill's reference supplier does not depend on the platform's sort or on one ulp.

At the catalogue seed two suppliers share a p90 of 16.1 days; np.percentile's
interpolation gives them the same bits on one platform and bits one ulp apart on
another, and the golden recorded S5 while CI chose S3 and failed with a
different set of pairwise tests."""
import numpy as np
import pandas as pd

from avaloka.skills.datasets.lead_time_variability import reference_supplier

_EXACT_TIE = pd.Series({"S1": 17.0, "S2": 17.0, "S3": 16.100000000000023, "S5": 16.100000000000023, "S6": 16.0})


def test_exact_tie_picks_the_lower_name_at_the_median():
    assert reference_supplier(_EXACT_TIE) == "S5"


def test_one_ulp_apart_is_still_a_tie():
    one_ulp = _EXACT_TIE.copy()
    one_ulp["S5"] = 16.1                       # the other platform's bits: S5 now sorts first unrounded
    assert np.nextafter(16.1, 17.0) <= 16.100000000000023  # they really differ only at the last bits
    assert reference_supplier(one_ulp) == reference_supplier(_EXACT_TIE) == "S5"


def test_input_order_does_not_matter():
    shuffled = _EXACT_TIE.loc[["S5", "S1", "S6", "S3", "S2"]]
    assert reference_supplier(shuffled) == "S5"
