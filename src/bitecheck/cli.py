"""`bitecheck scan PATH`."""
import argparse
import logging
import os
import signal
import subprocess
import sys
from datetime import date
from pathlib import Path

import anthropic
from packaging.version import Version

from .envs import Unbuildable, recipe_for
from .llm import Budget, chat_model
from .notes import fetch, index
from .scan import render, scan

NO_CREDENTIAL = "no API credential: run `ant auth login` or set ANTHROPIC_API_KEY"


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "bitecheck"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bitecheck", description="Find the known pandas bugs that your code "
                                     "hits, and prove each with a failing test.")
    command = parser.add_subparsers(required=True).add_parser("scan", help="scan a project")
    command.add_argument("path", type=Path)
    command.add_argument("--pandas", type=lambda v: str(Version(v)), help="default: the project's pandas== pin")
    command.add_argument("--date", type=date.fromisoformat, default=date.today(),
                         help="install nothing uploaded after this day (default: today)")
    command.add_argument("--passes", type=int, choices=range(1, 6), default=1, metavar="N",
                         help="search N times and test what any search names (1 to 5, default 1)")
    command.add_argument("--budget", type=int, help="most tokens to spend (default: 600000 for each pass)")
    args = parser.parse_args(argv)
    if not args.path.is_dir():
        parser.error(f"{args.path} is not a folder")
    logging.basicConfig(format="bitecheck: %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that sandboxes are removed on the way out
    try:
        models = {"finder": chat_model("finder"), "writer": chat_model("writer")}
        recipe = recipe_for(args.path, args.date.isoformat(), args.pandas)
        # shortcut: the notes are fetched once; delete the cache folder to see newer releases
        entries = index(fetch(cache_dir()), recipe.pandas)
        budget = Budget(600_000 * args.passes if args.budget is None else args.budget)
        report = scan(args.path, recipe, entries, budget=budget, passes=args.passes, **models)
    except (Unbuildable, OSError, subprocess.CalledProcessError, anthropic.AnthropicError) as error:
        print(f"bitecheck: {error}", file=sys.stderr)
        return 2
    except TypeError as error:  # how the Anthropic SDK says it found no credential
        if "authentication" not in str(error):
            raise
        print(f"bitecheck: {NO_CREDENTIAL}", file=sys.stderr)
        return 2
    for seen in report.opened:
        print(f"finder looked at: {seen}", file=sys.stderr)
    print(render(report))
    return 2 if report.stopped else 0


if __name__ == "__main__":
    sys.exit(main())
