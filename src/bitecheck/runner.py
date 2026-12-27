"""pytest and coverage in the sandbox."""
from dataclasses import dataclass


@dataclass
class Run:
    tests: dict[str, str]  # "classname::name" -> passed | failed | error | skipped
    failures: dict[str, str]  # same keys -> traceback text
    executed: dict[str, set[int]]  # project-relative path -> line numbers
    log: str
