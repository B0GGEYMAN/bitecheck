"""Release notes -> entries after your version."""
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from packaging.version import Version

PANDAS = "https://github.com/pandas-dev/pandas"
WHATSNEW = "doc/source/whatsnew"
# the title of notes still being written: "What's new in 3.2.0 (Month XX, 2027)"
UNRELEASED = re.compile(r"^What's new in .*\bXX\b", re.MULTILINE)


@dataclass(frozen=True)
class Entry:
    issues: frozenset[int]
    version: str
    text: str


def releases(notes: Path, after: str, through: str | None = None) -> list[str]:
    """Released versions after `after`, oldest first. With `through`, stop at the next x.y.0, or at
    `through` if that is later; with no later x.y.0 there is nowhere to stop."""
    named = (re.fullmatch(r"v(\d+\.\d+\.\d+)\.rst", p.name) for p in notes.glob("v*.rst"))
    later = sorted(v for v in (Version(m[1]) for m in named if m) if v > Version(after)
                   and not UNRELEASED.search((notes / f"v{v}.rst").read_text(encoding="utf-8")))
    minor = next((v for v in later if v.micro == 0), None)
    if through and minor:
        later = [v for v in later if v <= max(minor, Version(through))]
    return [str(v) for v in later]


def index(notes: Path, after: str, through: str | None = None) -> list[Entry]:
    """One entry for every bullet or paragraph of those releases that cites an issue."""
    found = []
    for version in releases(notes, after, through):
        source = (notes / f"v{version}.rst").read_text(encoding="utf-8")
        for block in re.split(r"\n\s*\n|\n(?=- )", source):
            text = " ".join(line.strip() for line in block.split("\n") if line.strip()).removeprefix("- ")
            issues = frozenset(int(n) for cited in re.findall(r":issue:`([^`]+)`", text)
                               for n in re.findall(r"\d+", cited))
            if issues:
                found.append(Entry(issues, version, _plain(text)))
    return found


def _plain(text: str) -> str:
    """Release-note markup as ordinary text."""
    text = re.sub(r":issue:`([^`]+)`", r"GH \1", text)
    return re.sub(r":\w+:`~?([^`]+)`", r"\1", text).replace("``", "`")


def fetch(cache: Path) -> Path:
    """The folder of pandas' release notes, cloned into `cache` on first use."""
    repo = cache / "pandas"
    notes = repo / WHATSNEW
    if not (repo / ".git").is_dir():
        subprocess.run(["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", PANDAS, str(repo)],
                       check=True)
    if not notes.is_dir():  # also finishes a first fetch that stopped after the clone
        subprocess.run(["git", "-C", str(repo), "sparse-checkout", "set", WHATSNEW], check=True)
    return notes
