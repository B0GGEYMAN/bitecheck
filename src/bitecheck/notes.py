"""Release notes -> entries after your version."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    issues: frozenset[int]
    version: str
    text: str
