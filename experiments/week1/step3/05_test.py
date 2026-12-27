"""Nullable boolean columns must survive Altair's DataFrame interchange path.

pandas GH 55332: DataFrame.__dataframe__ mishandled the "boolean" dtype.
This file was written without being run against either pandas version.
"""
import pandas as pd

import altair as alt


class InterchangeOnlyFrame:
    """A non-pandas dataframe that exposes only the interchange protocol.

    Altair serializes pandas DataFrames without the protocol, so the wrapper is
    what sends the data through pandas' ``DataFrame.__dataframe__``.
    """

    def __init__(self, df):
        self._df = df

    def __dataframe__(self, *args, **kwargs):
        return self._df.__dataframe__(*args, **kwargs)


def test_nullable_boolean_column_through_interchange_protocol():
    df = pd.DataFrame({"flag": pd.array([True, False, None, True], dtype="boolean")})

    chart = alt.Chart(InterchangeOnlyFrame(df)).mark_point().encode(x="flag")
    spec = chart.to_dict()

    assert spec["encoding"]["x"] == {"field": "flag", "type": "nominal"}
    assert spec["datasets"][spec["data"]["name"]] == [
        {"flag": True},
        {"flag": False},
        {"flag": None},
        {"flag": True},
    ]
