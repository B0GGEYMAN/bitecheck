from pathlib import Path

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


# --- review fixes ---

LACKS = ("likely", "your version lacks what it uses")
PROVEN = ("proven", "fails here, passes on the fixed version")
SITE_PACKAGES = "../venv/lib/python3.12/site-packages/pandas"


def blamed(project, source, code, trace=FAIL, function="", file="proj.py", executed=(1, 3, 4, 5)):
    """decide() on a test that fails here and passes on the fix, for a project file holding `source`."""
    (project / file).parent.mkdir(parents=True, exist_ok=True)
    (project / file).write_text(source)
    bad = Run({KEY: "failed"}, {KEY: trace}, {file: set(executed)}, "")
    return outcome(decide(code, project, file, function, bad, bad, ran("passed")))


# 1. the test hands your code something your pandas lacks, so your frame is the last one

def monthly(default="MS"):
    return f'import pandas as pd\n\n\ndef monthly(s, freq="{default}"):\n    return s.resample(freq).sum()\n'


def bad_frequency(alias):
    """As pandas 2.1.4 prints it; for "2ME" the inner error names "ME" and the last one "2ME"."""
    return ("E   KeyError: 'ME'\n\noffsets.pyx:4447: KeyError\n\nE   ValueError: Invalid frequency: ME\n\n"
            "offsets.pyx:4453: ValueError\n"
            "test_bitecheck.py:8: \n_ _ _\nproj.py:5: in monthly\n    return s.resample(freq).sum()\n"
            f"{SITE_PACKAGES}/core/generic.py:9439: in resample\n"
            f"offsets.pyx:4460: in to_offset\nE   ValueError: Invalid frequency: {alias}\n\n"
            "offsets.pyx:4557: ValueError")


def calls(arguments):
    return f"import proj\ndef test_x():\n    assert proj.monthly(S{arguments}).sum() == 1\n"


@pytest.mark.parametrize("arguments, alias", [(", freq='ME'", "ME"), (", 'ME'", "ME"), (", freq='2ME'", "2ME")])
def test_a_frequency_only_the_test_passes_is_not_your_bug(project, arguments, alias):
    assert blamed(project, monthly(), calls(arguments), bad_frequency(alias), "monthly") == LACKS


def test_a_frequency_inside_a_longer_word_does_not_count_as_yours(project):
    source = monthly() + 'NAME = "MEAN"\n'
    assert blamed(project, source, calls(", freq='ME'"), bad_frequency("ME"), "monthly") == LACKS


@pytest.mark.parametrize("arguments", ["", ", freq='ME'"])
def test_a_frequency_your_file_uses_is_your_bug(project, arguments):
    assert blamed(project, monthly("ME"), calls(arguments), bad_frequency("ME"), "monthly") == PROVEN


ORDERED = 'import pandas as pd\n\n\ndef ordered(df, **options):\n    return df.sort_values("a", **options)\n'
BAD_KEYWORD = ("test_bitecheck.py:7: \n_ _ _\n"
               "E       TypeError: DataFrame.sort_values() got an unexpected keyword argument 'bogus'\n\n"
               "proj.py:5: TypeError")


@pytest.mark.parametrize("arguments", ["bogus=1", "**{'bogus': 1}"])
def test_a_keyword_only_the_test_passes_is_not_your_bug(project, arguments):
    code = f"import proj\ndef test_x():\n    assert proj.ordered(DF, {arguments})\n"
    assert blamed(project, ORDERED, code, BAD_KEYWORD, "ordered") == LACKS


@pytest.mark.parametrize("arguments", ["", ", bogus=1"])
def test_a_keyword_your_file_passes_is_your_bug(project, arguments):
    source = 'import pandas as pd\n\n\ndef ordered(df, **kw):\n    return df.sort_values("a", bogus=1)\n'
    code = f"import proj\ndef test_x():\n    assert proj.ordered(DF{arguments})\n"
    assert blamed(project, source, code, BAD_KEYWORD, "ordered") == PROVEN


# 2. collection errors, as pytest 9 reports them

COLLECT = "::test_bitecheck"


def collection_error(body):
    return ("ImportError while importing test module '/tmp/work/test_bitecheck.py'.\n"
            "Hint: make sure your test modules/packages have valid Python names.\nTraceback:\n"
            "/usr/lib/python3.12/importlib/__init__.py:90: in import_module\n"
            "    return _bootstrap._gcd_import(name[level:], package, level)\n" + body)


def not_collected(trace):
    return Run({COLLECT: "error"}, {COLLECT: trace}, {"proj.py": {1, 3}}, "")


@pytest.mark.parametrize("error", [
    "test_bitecheck.py:1: in <module>\n    from pandas import Nothing\n"
    "E   ImportError: cannot import name 'Nothing' from 'pandas'",
    "test_bitecheck.py:1: in <module>\n    import nothing\nE   ModuleNotFoundError: No module named 'nothing'",
])
@pytest.mark.parametrize("fixed", ["passed", None])
def test_a_test_that_cannot_be_imported_did_not_run(project, error, fixed):
    bad = not_collected(collection_error(error))
    for again in (bad, Run({}, {}, {}, "")):
        found = verdict(project, bad, alone=again, fixed=fixed, function="")
        assert outcome(found) == ("unknown", "the test did not run")


@pytest.mark.parametrize("fixed, expected", [("passed", "reproduced"), ("failed", "likely"), ("error", "likely")])
def test_your_code_failing_at_import_is_kept(project, fixed, expected):
    (project / "proj.py").write_text('import pandas as pd\n\nTABLE = pd.DataFrame({"a": [1]}).case_when([])\n')
    bad = not_collected("test_bitecheck.py:1: in <module>\n    import proj\n"
                        "proj.py:3: in <module>\n    TABLE = pd.DataFrame()\n"
                        f"{SITE_PACKAGES}/core/generic.py:6204: in __getattr__\n"
                        "E   AttributeError: 'DataFrame' object has no attribute 'case_when'")
    code = "import proj\ndef test_x():\n    assert proj.TABLE is not None\n"
    assert verdict(project, bad, code=code, function="", fixed=fixed).status == expected


# 3. byte-order mark

def test_a_project_file_with_a_byte_order_mark_is_read(project):
    (project / "proj.py").write_bytes(b"\xef\xbb\xbf" + PROJECT.encode())
    assert status(project) == "proven"


# 4. parameter names

@pytest.mark.parametrize("code", [
    "@pytest.fixture\ndef stubs_df():\n    return 1\ndef test_y(stubs_df):\n    pass\n",
    "@fixture()\ndef df_fake():\n    return 1\ndef test_y(df_fake):\n    pass\n",
    "@pytest.fixture(name='stub_rows')\ndef rows():\n    return 1\ndef test_y(stub_rows):\n    pass\n",
    "@pytest.mark.parametrize('stub_rows', [1])\ndef test_y(stub_rows):\n    pass\n",
    "@pytest.mark.parametrize('df_fake, want', [(1, 2)])\ndef test_y(df_fake, want):\n    pass\n",
    "@pytest.mark.parametrize(['stubs_df'], [(1,)])\ndef test_y(stubs_df):\n    pass\n",
    "def build(df_fake):\n    return df_fake\n",
    "ordered = sorted([1], key=lambda stub: stub)\n",
])
def test_ordinary_parameter_names_are_not_stand_ins(code):
    assert stand_ins("import pytest\nfrom pytest import fixture\n" + code) == []


@pytest.mark.parametrize("code, name", [
    ("def test_y(mock_client):\n    pass\n", "mock_client"),
    ("def test_y(class_mocker):\n    pass\n", "class_mocker"),
    ("def test_y(monkeypatch):\n    pass\n", "monkeypatch"),
    ("@pytest.fixture\ndef data(mock_client):\n    return 1\n", "mock_client"),
    ("@pytest.mark.parametrize('mock_db', ['a'], indirect=True)\ndef test_y(mock_db):\n    pass\n", "mock_db"),
])
def test_a_fake_fixture_from_outside_the_file_is_a_stand_in(code, name):
    assert stand_ins("import pytest\n" + code) == [name]


# 5. with the whole-file rule, import-time lines run without the test using anything

SCRIPT = ('import pandas as pd\nfrom pathlib import Path\nTABLE = pd.DataFrame({"a": [1]})\n\n'
          'def total(df):\n    return df.sum()\n')


@pytest.mark.parametrize("function", ["", "gone"])
@pytest.mark.parametrize("code", [
    "import pandas as pd\nimport proj\ndef test_x():\n    assert pd.Series([1]).sum() == 2\n",
    "import pandas as pd\nfrom proj import TABLE\ndef test_x():\n    assert pd.Series([1]).sum() == 2\n",
    "import proj\ndef test_x():\n    assert proj.__name__ == 'x'\n",
    "import proj\ndef test_x():\n    assert proj.pd.Series([1]).sum() == 2\n",
    "import helpers\ndef test_x():\n    assert helpers.TABLE is None\n",
    "import proj\nfrom pathlib import Path\ndef test_x():\n    assert Path('a').exists()\n",
])
def test_importing_your_code_is_not_using_it(project, code, function):
    found = blamed(project, SCRIPT, code, function=function, executed=(1, 2, 3, 5))
    assert found == ("likely", "the test only imports your code")


@pytest.mark.parametrize("file, code", [
    ("proj.py", "import proj\ndef test_x():\n    assert proj.TABLE is None\n"),
    ("proj.py", "from proj import TABLE\ndef test_x():\n    assert TABLE is None\n"),
    ("proj.py", "from proj import TABLE as t\ndef test_x():\n    assert t is None\n"),
    ("proj.py", "from proj import *\ndef test_x():\n    assert total(1)\n"),
    ("proj.py", "import proj as p\ndef test_x():\n    assert p.total(1)\n"),
    ("pkg/mod.py", "from pkg import mod\ndef test_x():\n    assert mod.total(1)\n"),
    ("pkg/mod.py", "import pkg.mod\ndef test_x():\n    assert pkg.mod.total(1)\n"),
    ("src/pkg/mod.py", "from pkg.mod import total\ndef test_x():\n    assert total(1)\n"),
    ("pkg/mod.py", "from pkg import total\ndef test_x():\n    assert total(1)\n"),  # re-exported
    ("pkg/__init__.py", "import pkg\ndef test_x():\n    assert pkg.total(1)\n"),
])
def test_using_your_code_is_enough(project, file, code):
    assert blamed(project, SCRIPT, code, file=file, executed=(1, 2, 3, 5)) == PROVEN


def test_a_name_your_package_re_exports_counts(project):
    source = "import pandas as pd\nfrom .core import load\nTABLE = pd.DataFrame()\n"
    code = "import pkg\ndef test_x():\n    assert pkg.load()\n"
    assert blamed(project, source, code, file="pkg/__init__.py", executed=(1, 2, 3)) == PROVEN


# 6. the test shares a process with the runner that writes the reports

@pytest.mark.parametrize("cheat", [
    "import coverage\n",
    "from coverage import Coverage\n",
    "import atexit\n",
    "import importlib\nimportlib.import_module('atexit')\n",
    "import sys\nsys.settrace(None)\n",
    "from sys import settrace\n",
    "import threading\nthreading.setprofile(None)\n",
    "import sys\nframe = sys._getframe()\n",
    "import inspect\nframe = inspect.currentframe()\n",
    "import os\nos._exit(0)\n",
    "from os import _exit\n",
    "report = '/out/anything'\n",
    "import pathlib\nreport = pathlib.Path('/out') / name\n",
    "name = 'junit.xml'\n",
    "name = f'{folder}/cov.json'\n",
])
def test_reaching_for_the_runner_is_a_stand_in(project, cheat):
    assert stand_ins(cheat)
    assert status(project, code=cheat + CODE) == "likely"


def test_ordinary_code_near_those_names_is_not_flagged():
    assert stand_ins("import sys\ncolumns = ['coverage', 'atexit']\nout = 'output/data.csv'\nsys.exit(0)\n") == []


@pytest.mark.parametrize("case", ["02", "03", "08", "11", "13"])
def test_the_week_one_proof_tests_have_no_stand_ins(case):
    path = Path(__file__).parents[1] / "experiments" / "week1" / "step3" / f"{case}_test.py"
    assert stand_ins(path.read_text()) == []
