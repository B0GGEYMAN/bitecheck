"""An example with a real pandas 3.0.1 bug in it (GH 64825), to try BiteCheck on."""
import pandas as pd


def stack_by_band(measurements: list[pd.Series], bands: pd.IntervalIndex) -> pd.Series:
    """One series with the band as the outer index level, in the order the bands are given; bands may overlap."""
    return pd.concat(measurements, keys=bands, levels=[bands], names=["band"])


def total(measurements: list[pd.Series]) -> float:
    return float(sum(series.sum() for series in measurements))
