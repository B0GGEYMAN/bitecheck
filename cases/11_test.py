import numpy as np
import pandas as pd

from skfda import FDataGrid


def test_row_slice_of_dataframe_with_fdatagrid_column():
    data_matrix = np.arange(20, dtype=float).reshape(4, 5)
    fd = FDataGrid(
        data_matrix=data_matrix,
        grid_points=np.linspace(0, 1, 5),
    )
    df = pd.DataFrame({"fd": fd})

    # pandas 1.3.0 passes (Ellipsis, slice) to FDataGrid.__getitem__ here
    result = df.iloc[1:3]["fd"].array

    assert isinstance(result, FDataGrid)
    assert len(result) == 2
    np.testing.assert_array_equal(result.data_matrix, fd.data_matrix[1:3])
