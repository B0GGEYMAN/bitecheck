"""One locked-down docker run."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    code: int
    log: str  # the last 64 KiB of stdout and stderr
