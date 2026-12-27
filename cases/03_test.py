import pandas as pd

from transport_data.jrc import _fill_unit_measure


def test_fill_unit_measure_with_string_mode():
    """_fill_unit_measure() works when the MODE column has the string dtype.

    With pandas 3.0.0, Series.unique() on a string column returns an ExtensionArray
    that lacks .item() (pandas GH 63876).
    """
    df = pd.DataFrame(
        {
            "MODE": ["ROAD", "ROAD"],
            "U0": pd.Series([None, None], dtype=object),
            "U1": pd.Series([None, None], dtype=object),
            "OBS_VALUE": [1.0, 2.0],
        }
    )

    result = _fill_unit_measure(df, "New vehicle-registrations")

    assert result["UNIT_MEASURE"].tolist() == ["vehicle", "vehicle"]
    assert result["OBS_VALUE"].tolist() == [1.0, 2.0]
    assert "U0" not in result.columns
    assert "U1" not in result.columns
