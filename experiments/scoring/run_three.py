"""Whole scans with three search passes, keeping what each pass named. Cases not yet read, so unofficial."""
import importlib
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from bitecheck import evaluate
from bitecheck.cases import load
from bitecheck.llm import Budget, chat_model
from bitecheck.notes import fetch, index
from bitecheck.scan import render

PASSES = int(os.environ.get("PASSES", 3))
scratch = Path("/tmp/claude-0/s/886733910421/scratchpad")
out = scratch / os.environ.get("OUT", "scores/alternate")
out.mkdir(exist_ok=True)
done = out / "results.jsonl"
finished = {json.loads(line)["case"] for line in done.read_text().splitlines() if '"error"' not in line} \
    if done.exists() else set()
notes = fetch(scratch / "smoke/cache/bitecheck")
cases = {case.id: case for case in load(Path("/home/user/bitecheck/cases"))}
scanning = importlib.import_module("bitecheck.scan")
real_find, real_scan = scanning.find, evaluate.scan
for number in sys.argv[1:]:
    if number in finished:  # already paid for
        continue
    case, named = cases[number], []

    def find(*args, named=named, **kwargs):
        found = real_find(*args, **kwargs)
        named.append([f"{s.issue} {s.file}:{s.function}" for s in found])
        return found

    def keep(*args, case=case, named=named, **kwargs):  # the report was paid for: save all of it
        report = real_scan(*args, **kwargs | {"budget": Budget(600_000 * PASSES), "passes": PASSES})
        tests = "".join(f"\n\n### {f.suspect.file} :: {f.suspect.function} GH {f.suspect.issue}: "
                        f"{f.verdict.status}, {f.verdict.reason}\n{f.test}" for f in report.findings)
        (out / f"{case.id}.report.txt").write_text(render(report) + tests + "\n\neach pass named:\n"
                                                   + "\n".join(map(str, named)))
        if report.stopped and "paused" in report.stopped:
            raise RuntimeError(report.stopped)  # half a scan is not a result
        return report

    scanning.find, evaluate.scan = find, keep
    try:
        result = evaluate.first_version(case, index(notes, case.bug, through=case.fix), chat_model("finder"),
                                        chat_model("writer"), scratch / "cases")
        line = asdict(result) | {"passes": named}
    except Exception as error:
        line = {"case": case.id, "error": f"{type(error).__name__}: {error}"[:600], "passes": named}
    print(json.dumps(line), flush=True)
    with done.open("a") as handle:
        handle.write(json.dumps(line) + "\n")
    if "claude code failed" in line.get("error", "") or "paused" in line.get("error", ""):
        break
