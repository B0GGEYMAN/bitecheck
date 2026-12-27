"""The build plan's Task 5 tests, word for word, against step6's verdict rules. Run: pytest."""
import pytest

from step6 import Run, counting_lines, decide, new_api_failure, stand_ins

PROJECT = "import pandas as pd\n\ndef total(df):\n    return df.sum()\n\ndef other():\n    return 1\n"
CODE = "import proj\ndef test_x():\n    assert proj.total([1]) == 1\n"
FAIL = "test_bitecheck.py:3: AssertionError"
KEY = "test_bitecheck::test_x"

def ran(status, executed=(), trace=""):
    return Run({KEY: status}, {KEY: trace} if status == "failed" else {}, {"proj.py": set(executed)}, "")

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
