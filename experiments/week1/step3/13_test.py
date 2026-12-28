import csv
import io
import os
import sys

import pandas

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib_materialize'),
)

from datamart_materialize.stata import stata_to_csv  # noqa: E402


def test_stata_to_csv_converts_every_row(tmp_path):
    source = str(tmp_path / 'input.dta')
    pandas.DataFrame(
        {
            'id': [1, 2, 3],
            'name': ['alice', 'bob', 'carol'],
            'score': [1.5, 2.25, 3.0],
        },
        columns=['id', 'name', 'score'],
    ).to_stata(source, write_index=False)

    dest = io.StringIO(newline='')
    stata_to_csv(source, dest)

    rows = list(csv.reader(io.StringIO(dest.getvalue(), newline='')))
    assert rows == [
        ['id', 'name', 'score'],
        ['1', 'alice', '1.5'],
        ['2', 'bob', '2.25'],
        ['3', 'carol', '3'],
    ]
