import pytest

from bitecheck.envs import Recipe, image
from bitecheck.runner import run_tests

pytestmark = [pytest.mark.docker, pytest.mark.network]
RECIPE = Recipe("3.12", "3.0.1", (), "2026-03-24")


def test_project_settings_do_not_interfere(tmp_path):
    (tmp_path / "proj.py").write_text(
        "import warnings\ndef f():\n    warnings.warn('old', FutureWarning)\n    return 1\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\nfilterwarnings = error\naddopts = --no-such-flag\n")
    (tmp_path / ".coveragerc").write_text("[run]\nomit = proj.py\n")
    code = "import proj\ndef test_f():\n    assert proj.f() == 1\n"
    got = run_tests(tmp_path, image(RECIPE), RECIPE, test_code=code, coverage=True)
    assert got.tests == {"test_bitecheck::test_f": "passed"}, got.log
    assert {3, 4} <= got.executed["proj.py"]
    assert "test_bitecheck.py" not in got.executed
    assert not (tmp_path / "test_bitecheck.py").exists()


def test_an_installed_copy_counts_as_your_code(tmp_path):
    (tmp_path / "lib" / "pkg").mkdir(parents=True)
    (tmp_path / "lib" / "pkg" / "__init__.py").write_text("def f():\n    return 1\n")
    recipe = Recipe("3.12", "3.0.1", (), "2026-03-24", path=("../site",),
                    prepare=(("cp", "-r", "lib/pkg", "../site/"),))
    code = "import pkg\ndef test_f():\n    assert pkg.f() == 2\ndef test_g():\n    pass\n"
    got = run_tests(tmp_path, image(recipe), recipe, test_code=code, coverage=True,
                    select=("test_bitecheck.py::test_f",))
    assert got.tests == {"test_bitecheck::test_f": "failed"}, got.log
    assert "assert 1 == 2" in got.failures["test_bitecheck::test_f"]
    assert 2 in got.executed["lib/pkg/__init__.py"]


def test_secrets_and_links_stay_out_and_an_import_error_is_an_entry(tmp_path):
    (tmp_path / ".env").write_text("TOKEN=1")
    (tmp_path / "link").symlink_to("/etc/hostname")
    code = ("import os\ndef test_f():\n    assert not os.path.lexists('.env') and not os.path.lexists('link')\n")
    assert run_tests(tmp_path, image(RECIPE), RECIPE, test_code=code).tests == {"test_bitecheck::test_f": "passed"}
    got = run_tests(tmp_path, image(RECIPE), RECIPE, test_code="import nothing_here\n")
    assert got.tests == {"::test_bitecheck": "error"}, got.log
