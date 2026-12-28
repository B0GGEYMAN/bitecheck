import pandas as pd

from altair.utils.core import parse_shorthand


def test_nullable_boolean_field_gets_a_type():
    """With pandas 2.1.1 the interchange column of a "boolean" series has no readable dtype (GH 55332)."""
    data = pd.DataFrame({"flag": pd.array([True, False, None], dtype="boolean")})

    assert parse_shorthand("flag", data) == {"field": "flag", "type": "nominal"}
