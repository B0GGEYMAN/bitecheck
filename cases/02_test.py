import pandas as pd

from pylife.utils.histogram import rebin_histogram


def test_rebin_2d_histogram_with_overlapping_intervals_in_one_dimension():
    # Rebinning "a" groups by "b", so the overlapping "b" intervals become
    # the concat keys inside groupby().apply() (pandas GH 64825).
    a_bins = pd.interval_range(0.0, 2.0, periods=2)
    b_bins = pd.IntervalIndex.from_tuples([(0.0, 2.0), (1.0, 3.0)])
    histogram = pd.Series(
        [10.0, 20.0, 30.0, 40.0],
        index=pd.MultiIndex.from_product([a_bins, b_bins], names=["a", "b"]),
    )
    binning = pd.interval_range(0.0, 4.0, periods=2)

    result = rebin_histogram(histogram, binning)

    expected = pd.Series(
        [70.0, 30.0, 0.0, 0.0],
        index=pd.MultiIndex.from_product([binning, binning], names=["a", "b"]),
    )
    pd.testing.assert_series_equal(result, expected)
