"""The rules that set a status. Code decides, never a model."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str
