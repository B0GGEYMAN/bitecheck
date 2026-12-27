"""Recipe -> docker image."""
from dataclasses import dataclass


class Unbuildable(Exception):
    pass


@dataclass(frozen=True)
class Recipe:
    python: str
    pandas: str
    requires: tuple[str, ...]
    date: str  # newest upload allowed
    from_source: tuple[str, ...] = ()
    build_requires: tuple[str, ...] = ()
    prepare: tuple[tuple[str, ...], ...] = ()
    path: tuple[str, ...] = (".",)
    env: tuple[tuple[str, str], ...] = ()
