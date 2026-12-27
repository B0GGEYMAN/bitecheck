import numpy as np
import pandas as pd

from pylife.utils.histogram import rebin_histogram


def test_a_bin_touched_only_by_an_empty_class_stays_empty():
    histogram = pd.Series([1.0, 5.0], index=pd.IntervalIndex.from_tuples([(0.0, 0.0), (2.0, 3.0)]))
    binning = pd.IntervalIndex.from_tuples([(-1.0, 1.0), (1.0, 3.0)])
    result = rebin_histogram(histogram, binning, nan_default=True)
    assert np.isnan(result.iloc[0]), list(result)
