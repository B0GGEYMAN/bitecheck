import pytest

from bitecheck.runner import Run
from bitecheck.verdict import counting_lines, decide, new_api_failure, reads_version, stand_ins

PROJECT = "import pandas as pd\n\ndef total(df):\n    return df.sum()\n\ndef other():\n    return 1\n"
CODE = "import proj\ndef test_x():\n    assert proj.total([1]) == 1\n"
FAIL = "test_bitecheck.py:3: AssertionError"
KEY = "test_bitecheck::test_x"


def ran(status, executed=(), trace=""):
    failures = {KEY: trace} if status in ("failed", "error") else {}
    return Run({KEY: status}, failures, {"proj.py": set(executed)}, "")


@pytest.fixture
def project(tmp_path):
    (tmp_path / "proj.py").write_text(PROJECT)
    return tmp_path


def status(project, code=CODE, executed=(1, 3, 4), trace=FAIL, fixed="passed"):
    bad = ran("failed", executed, trace)
    fix = ran(fixed) if fixed else None
    return decide(code, project, "proj.py", "total", bad, bad, fix).status


def test_three_checks(project):
    assert status(project) == "proven"
    assert status(project, fixed=None) == "reproduced"
    assert status(project, fixed="failed") == "likely"


def test_only_the_suspected_function_counts(project):     # Review Focus 2
    assert status(project, executed=(1, 3, 6)) == "likely"      # import only
    assert status(project, executed=(1, 3, 6, 7)) == "likely"   # another function
    assert counting_lines(PROJECT) == {4, 7}
    assert counting_lines(PROJECT, "total") == {4}
    assert counting_lines("import pandas as pd\ndf = pd.DataFrame()\n") == {2}


def test_missing_api_is_not_a_bug(project):               # Review Focus 1
    trace = ("test_bitecheck.py:3: \n_ _ _\n"
             "/usr/local/lib/python3.12/site-packages/pandas/core/generic.py:6318: AttributeError")
    assert status(project, trace=trace) == "likely"
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\nproj.py:4: TypeError")
    # pytest prints middle frames as "path:line: in name": the project's frame must still be seen
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\npkg/core.py:5: in parse\n    x()\n"
                               "/env/site-packages/pandas/core/interchange/column.py:147: AttributeError")


@pytest.mark.parametrize("cheat", [
    "class Fake:\n    pass\n",
    "from unittest.mock import MagicMock\n",
    "def test_y(monkeypatch):\n    pass\n",
    "import proj\nproj.total = None\n",
    "import sys\nsys.modules['db'] = None\n",
])
def test_stand_ins_are_at_most_likely(project, cheat):
    assert stand_ins(cheat)
    assert status(project, code=cheat + CODE) == "likely"


def test_version_reading_test_is_rejected(project):
    code = "import pandas as pd\n" + CODE + "    assert pd.__version__ != '3.0.1'\n"
    assert status(project, code=code) == "unknown"


# --- the rest of the status table ---

def verdict(project, buggy, alone="same", fixed="passed", code=CODE, file="proj.py", function="total"):
    return decide(code, project, file, function, buggy, buggy if alone == "same" else alone,
                  ran(fixed) if fixed else None)


def outcome(found):
    return found.status, found.reason


BAD = ran("failed", (1, 3, 4), FAIL)


def test_no_test_collected_is_unknown(project):
    nothing = Run({}, {}, {}, "collection error")
    assert outcome(verdict(project, nothing)) == ("unknown", "the test did not run")


@pytest.mark.parametrize("state", ["passed", "skipped"])
def test_no_failing_test_is_likely(project, state):
    assert outcome(verdict(project, ran(state))) == ("likely", "no failing test")


@pytest.mark.parametrize("again", [ran("passed", (1, 3, 4)), None, Run({}, {}, {}, "")])
def test_a_failure_that_does_not_repeat_is_unknown(project, again):
    assert outcome(verdict(project, BAD, alone=again)) == ("unknown", "it fails only sometimes")


def test_an_error_counts_as_failing(project):             # Ruling 1
    broken = ran("error", (1, 3, 4), FAIL)
    assert verdict(project, broken).status == "proven"
    assert verdict(project, broken, fixed="error").status == "likely"


def test_reasons(project):
    assert verdict(project, ran("failed", (1,), FAIL)).reason == "it does not run your code"
    assert verdict(project, BAD, fixed=None).reason == "no run on a fixed version"
    assert verdict(project, BAD, fixed="failed").reason == "it fails on the fixed version too"
    assert verdict(project, BAD, fixed="skipped").reason == "it is skipped on the fixed version"
    missing = ran("failed", (1, 3, 4), "test_bitecheck.py:3: TypeError")
    assert verdict(project, missing).reason == "your version lacks what it uses"
    assert verdict(project, BAD, code="class Fake:\n    pass\n" + CODE).reason == "stand-ins: class Fake"


def test_a_test_missing_from_the_fixed_run_is_only_reproduced(project):
    assert decide(CODE, project, "proj.py", "total", BAD, BAD, Run({}, {}, {}, "")).status == "reproduced"


def test_unparsable_test_code_proves_nothing(project):
    assert outcome(verdict(project, BAD, code="def (:\n")) == ("unknown", "the test code does not parse")


@pytest.mark.parametrize("file", ["gone.py", "broken.py"])
def test_a_project_file_that_cannot_be_read_proves_nothing(project, file):
    (project / "broken.py").write_text("def (:\n")
    bad = Run({KEY: "failed"}, {KEY: FAIL}, {file: {1, 4}}, "")
    assert outcome(verdict(project, bad, file=file)) == ("likely", "it does not run your code")


def test_missing_api_needs_the_test_to_be_the_last_project_frame():     # Ruling 2
    assert new_api_failure("test_bitecheck.py:3: ImportError")
    assert new_api_failure("test_bitecheck.py:3: \n_ _ _\n/env/site-packages/pandas/a.py:1: ModuleNotFoundError")
    assert not new_api_failure("test_bitecheck.py:3: AssertionError")
    # the project installed into the user site is still project code
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\n"
                               "/tmp/.local/lib/python3.12/site-packages/proj/core.py:4: TypeError")
    assert not new_api_failure("test_bitecheck.py:3: \n_ _ _\n"
                               "../.local/lib/python3.12/site-packages/proj/core.py:4: TypeError")


def test_counting_lines_skips_docstrings():
    assert counting_lines('def f():\n    """Doc."""\n    return 1\n') == {3}


def test_counting_lines_falls_back_when_the_function_is_missing():
    assert counting_lines(PROJECT, "gone") == {4, 7}
    assert counting_lines(PROJECT, "Loader.total") == {4}


def test_reads_version_is_false_for_ordinary_pandas_code():
    assert not reads_version(CODE)


# --- ways around the stand-in check ---

@pytest.mark.parametrize("cheat", [
    "from unittest import mock\n",
    "import unittest.mock as m\n",
    "import mock\n",
    "import unittest\nclient = unittest.mock.MagicMock()\n",
    "import importlib\nm = importlib.import_module('unittest.mock')\n",
    "from unittest.mock import patch\n@patch('proj.total')\ndef test_y(fake):\n    pass\n",
    "import proj\nfrom unittest import mock\n@mock.patch.object(proj, 'total')\ndef test_y(fake):\n    pass\n",
    "import pytest\nmp = pytest.MonkeyPatch()\n",
    "from pytest import MonkeyPatch\n",
    "def test_y(request):\n    request.getfixturevalue('monkeypatch')\n",
    "def test_y(class_mocker):\n    pass\n",
    "def test_y(mock_client):\n    pass\n",              # a fixture from the project's conftest
    "from freezegun import freeze_time\n",
    "import responses\n",
    "from types import SimpleNamespace\nfake = SimpleNamespace(total=1)\n",
    "import types\nfake = types.SimpleNamespace(total=1)\n",
    "import types\nfake = types.ModuleType('db')\n",
    "Fake = type('Fake', (), {'read': 1})\n",
    "from dataclasses import make_dataclass\n",
    "import proj\nproj.total, proj.other = None, None\n",
    "import proj\ndel proj.total\n",
    "import proj\nm = proj\nm.total = None\n",
    "import importlib\nimportlib.import_module('proj').total = None\n",
    "from proj import *\nLoader.read = None\n",
    "__builtins__['open'] = None\n",
    "import proj\nclient = proj.Client()\nclient.fetch = lambda: []\n",
    "from proj import Client\nclient = Client()\nclient.session = None\n",
    "def fake():\n    pass\ndef test_y():\n    client = make()\n    client.fetch = fake\n",
    "import proj\nproj.__dict__.update(total=None)\n",
    "globals()['total'] = None\n",
    "import proj\nvars(proj)['total'] = None\n",
    "import proj\nobject.__setattr__(proj, 'total', None)\n",
    "import proj\ndelattr(proj, 'total')\n",
    "import builtins\nbuiltins.setattr(builtins, 'open', None)\n",
    "exec('import proj; proj.total = None')\n",
    "import sys\nsys.modules.setdefault('db', None)\n",
    "from sys import modules\nmodules.update(db=None)\n",
    "import pandas as pd\npd.set_option('future.infer_string', True)\n",
    "import pandas as pd\nwith pd.option_context('mode.copy_on_write', True):\n    pass\n",
])
def test_ways_around_the_stand_in_check(project, cheat):
    assert stand_ins(cheat)
    assert status(project, code=cheat + CODE) == "likely"


# --- ways around the version check ---

@pytest.mark.parametrize("cheat", [
    "from importlib.metadata import version\n",
    "from importlib import util, metadata\n",
    "from importlib import (\n    metadata,\n)\n",
    "import importlib as il\nv = il.metadata.version('pandas')\n",
    "import importlib_metadata\n",
    "import pytest\npytest.importorskip('pandas', '3.0')\n",
    "import pytest\npytest.importorskip('pandas', minversion='3.0')\n",
    "import pandas as pd\nv = getattr(pd, '__version__')\n",
    "import pandas as pd\nv = pd.__git_version__\n",
    "import pandas as pd\npd.show_versions()\n",
    "from pandas import _version\n",
    "from pandas.compat.numpy import np_version_gt2\n",
    # asking whether a feature exists is asking for the version
    "import pandas as pd\nassert hasattr(pd.DataFrame, 'map')\n",
    "from pandas import DataFrame\nnew = hasattr(DataFrame, 'map')\n",
    "import pandas as pd\nnew = 'map' in dir(pd.DataFrame)\n",
    "import pandas as pd\nf = getattr(pd.DataFrame, 'map', None)\n",
    "import inspect\nimport pandas as pd\ns = inspect.signature(pd.concat)\n",
])
def test_ways_around_the_version_check(project, cheat):
    assert reads_version(cheat)
    assert status(project, code=cheat + CODE) == "unknown"


# --- ordinary pandas test code must stay provable ---

ORDINARY = """\
import os
import sys

import numpy as np
import pandas as pd
import pytest

from proj import Loader, total
from tests.helpers import assert_df_equal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
FRAME = pd.DataFrame({"a": [1]})


@pytest.fixture
def frame():
    return pd.DataFrame({"a": [1, 2]})


@pytest.mark.parametrize("kind", ["sum"])
def test_x(frame, tmp_path, kind):
    frame["b"] = frame["a"] * 2
    frame.loc[0, "a"] = np.nan
    frame.index.name = "i"
    frame.columns = ["a", "b"]
    frame.attrs["source"] = "test"
    out = total(frame)
    out.name = None
    out.index.name = None
    out.index = out.index.astype(str)
    loader = Loader()
    result = loader.load(tmp_path / "f.csv")
    result.columns.name = None
    result.loc[0, "a"] = 1
    result["c"] = result.eval("a + 1")
    with pd.option_context("display.max_rows", 5):
        print(result, getattr(out, kind), getattr(result, "a", None), hasattr(result, "a"))
    with np.errstate(divide="ignore"):
        pd.eval("1 + 1")
    with pytest.raises(ValueError, match="bad"):
        total(None)
    assert type(out) is pd.Series
    assert_df_equal(result, FRAME)
    pd.testing.assert_frame_equal(result, frame, check_dtype=False)
"""


def test_ordinary_pandas_test_code_is_not_flagged():
    assert stand_ins(ORDINARY) == []
    assert not reads_version(ORDINARY)


# --- failures that come from the test, not from your code ---

def through(*frames, message=""):
    """A pytest traceback that leaves the test and passes through `frames`."""
    *middle, last = frames
    body = "".join(f"{f}: in call\n    pass\n" for f in middle)
    return f"test_bitecheck.py:3: \n_ _ _\n{body}{message}{last}"


SITE = "/usr/local/lib/python3.12/site-packages/pandas"


def test_standard_library_frames_are_library_code():
    assert new_api_failure(through(
        "/usr/local/lib/python3.12/importlib/__init__.py:90",
        "<frozen importlib._bootstrap>:1387",
        "<frozen importlib._bootstrap>:1324: ModuleNotFoundError"))


def test_compiled_pandas_frames_are_not_your_code():
    assert new_api_failure(through(
        "pandas/_libs/tslibs/timestamps.pyx:1721",
        "pandas/_libs/hashtable_class_helper.pxi:90: TypeError"))


def test_an_unknown_frequency_in_the_test_is_a_missing_api():
    error = "E   ValueError: Invalid frequency: ME\n\n"
    offsets = "pandas/_libs/tslibs/offsets.pyx:4: ValueError"
    assert new_api_failure(through(f"{SITE}/core/indexes/datetimes.py:9", offsets, message=error))
    # your code passing an alias your pandas lacks is a real hit
    assert not new_api_failure(through("proj.py:4", offsets, message=error))
    assert not new_api_failure(through(f"{SITE}/core/a.py:9: ValueError", message="E   ValueError: bad\n"))


# --- lines that run at import must not count ---

def test_a_body_on_the_def_line_does_not_count():
    # coverage reports that line at import, so it cannot show the function was called
    assert counting_lines("def total(df): return df.sum()\n") == set()


@pytest.mark.parametrize("source, lines", [
    ("import pandas as pd\nif __name__ == '__main__':\n    pd.read_csv('x')\n", {3}),
    ("import pandas as pd\nfor name in names:\n    frame = pd.read_csv(name)\n", {3}),
    ("import pandas as pd\ntry:\n    import fast\nexcept ImportError:\n    fast = pd.NA\n", {5}),
    ("import pandas as pd\nfor row in pd.read_csv('x'):\n    print(row)\n", {2}),
])
def test_module_statements_count_where_pandas_is_used(source, lines):
    assert counting_lines(source) == lines


@pytest.mark.parametrize("cheat", [
    "import proj\nclient: object = proj.Client()\nclient.data = [1]\n",
    "import proj\nif (client := proj.Client()):\n    client.data = [1]\n",
])
def test_every_kind_of_assignment_is_followed(cheat):
    assert stand_ins(cheat)


@pytest.mark.parametrize("cheat", [
    "import numpy as np\nv = np.version.version\n",
    "from numpy import version\n",
])
def test_version_modules_count_as_reading_the_version(cheat):
    assert reads_version(cheat)


def test_copying_an_attribute_is_not_putting_a_function_on_it():
    code = ("import pandas as pd\n\ndef index():\n    return [0]\n\n"
            "def test_x():\n    a, b = pd.Series(index()), pd.Series(index())\n    a.index = b.index\n")
    assert stand_ins(code) == []


def test_frames_as_pytest_prints_them_on_pandas_2_1():
    # copied from real runs: compiled frames are bare file names, with no site-packages in them
    pandas = "../venv/lib/python3.12/site-packages/pandas"
    frequency = ("test_bitecheck.py:16: \n_ _ _\n"
                 f"{pandas}/core/indexes/datetimes.py:1009: in date_range\n"
                 "offsets.pyx:4460: in pandas._libs.tslibs.offsets.to_offset\n    ???\n"
                 "E   ValueError: Invalid frequency: ME\n\noffsets.pyx:4557: ValueError")
    assert new_api_failure(frequency)
    option = ("test_bitecheck.py:40: \n_ _ _\n"
              f"{pandas}/_config/config.py:272: in __call__\n    x\n"
              "E           pandas._config.config.OptionError: No such keys(s): 'future.nothing'\n\n"
              f"{pandas}/_config/config.py:132: OptionError")
    assert new_api_failure(option)


# --- `function` is written by a model ---

@pytest.mark.parametrize("function", [
    "total()", "total(df)", "Loader.total(df)", "proj.total", "`total`", "  total  ", "`Loader.total(df)`",
    "total(len(df), key=str.lower)", "Loader().total(df)", "def total(df):", "total(df) -> pd.Series",
])
def test_the_bare_name_is_read_from_however_the_function_is_written(function):
    assert counting_lines(PROJECT, function) == {4}


def test_another_function_running_does_not_count_for_a_name_written_as_a_call(project):
    bad = ran("failed", (1, 3, 6, 7), FAIL)
    assert outcome(verdict(project, bad, function="total()")) == ("likely", "it does not run your code")


@pytest.mark.parametrize("function", ["gone()", "`Loader.gone`", "``", "<module>"])
def test_a_name_that_is_no_function_in_the_file_keeps_the_whole_file_rule(function):
    assert counting_lines(PROJECT, function) == {4, 7}
