import pytest

from bitecheck.notes import fetch, index, releases

NOTE = """
Bug fixes
~~~~~~~~~
- Fixed bug in :meth:`DataFrame.sum` with ``skipna`` (:issue:`111`)
- Fixed two things (:issue:`222`, :issue:`333`)
  on two lines.

A plain paragraph about :func:`merge` (:issue:`444`).

- Not about any issue.
"""


@pytest.fixture
def notes(tmp_path):
    for v in ["3.0.0", "3.0.1", "3.0.2", "3.1.0", "3.1.1"]:
        (tmp_path / f"v{v}.rst").write_text(NOTE if v == "3.1.0" else "- x (:issue:`9`)\n")
    return tmp_path


def test_releases_after_installed(notes):
    assert releases(notes, "3.0.1") == ["3.0.2", "3.1.0", "3.1.1"]
    # `through`: up to the next x.y.0, and to `through` if that is later
    assert releases(notes, "3.0.1", through="3.0.2") == ["3.0.2", "3.1.0"]
    assert releases(notes, "3.0.1", through="3.1.1") == ["3.0.2", "3.1.0", "3.1.1"]


def test_releases_without_a_later_minor(notes):
    assert releases(notes, "3.1.0", through="3.1.0") == ["3.1.1"]
    assert releases(notes, "3.1.1", through="3.1.1") == []


def test_releases_skips_unreleased_notes(notes):
    (notes / "v3.1.1.rst").write_text("What's new in 3.1.1 (December XX, 2026)\n---\n")
    (notes / "v3.2.0.rst").write_text("What's new in 3.2.0 (Month XX, 2027)\n---\n")
    assert releases(notes, "3.0.2") == ["3.1.0"]
    assert releases(notes, "3.0.2", through="3.2.0") == ["3.1.0"]


def test_xx_in_the_body_does_not_hide_a_release(notes):
    (notes / "v3.1.1.rst").write_text("What's new in 3.1.1 (March 1, 2026)\n---\n- utf-XX (:issue:`9`)\n")
    assert releases(notes, "3.1.0") == ["3.1.1"]


def test_one_entry_per_bullet_or_paragraph(notes):
    got = [e for e in index(notes, "3.0.2", through="3.1.0") if e.version == "3.1.0"]
    assert [e.issues for e in got] == [{111}, {222, 333}, {444}]
    assert got[0].text == "Fixed bug in DataFrame.sum with `skipna` (GH 111)"
    assert got[1].text.endswith("on two lines.")


def test_fetch_reuses_an_existing_clone(tmp_path):
    whatsnew = tmp_path / "pandas" / "doc" / "source" / "whatsnew"
    whatsnew.mkdir(parents=True)
    (tmp_path / "pandas" / ".git").mkdir()
    assert fetch(tmp_path) == whatsnew


@pytest.mark.network
def test_fetch_gets_real_notes(tmp_path):
    assert any(26893 in e.issues for e in index(fetch(tmp_path), "3.0.1", through="3.0.1"))
