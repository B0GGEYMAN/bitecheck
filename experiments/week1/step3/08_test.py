import datetime as dt
from io import StringIO

import pytz

from htimeseries.htimeseries import HTimeseries


def test_read_keeps_local_time_and_utc_offset():
    f = StringIO("2020-01-01 00:00,1.0,\n2020-01-01 00:10,2.0,\n")

    ts = HTimeseries(f, default_tzinfo=pytz.FixedOffset(120))

    actual = [
        (timestamp.strftime("%Y-%m-%d %H:%M"), timestamp.utcoffset())
        for timestamp in ts.data.index
    ]
    offset = dt.timedelta(hours=2)
    assert actual == [("2020-01-01 00:00", offset), ("2020-01-01 00:10", offset)]
