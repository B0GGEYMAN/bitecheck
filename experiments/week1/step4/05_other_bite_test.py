import pandas as pd
import pytest
import altair as alt


@pytest.mark.parametrize("dtype", ["Int64", "UInt8", "Float64"])
def test_plain_chart(dtype):
    df = pd.DataFrame({"n": pd.array([1, 2, None], dtype=dtype)})
    alt.Chart(df).mark_point().encode(x="n").to_dict()
