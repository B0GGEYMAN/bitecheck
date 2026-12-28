"""Step 3 of the kill test: can one model call write a test that proves the bug?

The rule, written before any test existed. A case is proven when one test in the generated file
  1. fails on the buggy pandas with the project's old code,
  2. passes on the buggy pandas with the developer's workaround,
  3. passes on the fixed pandas (skipped only where the old code cannot run there),
and the file runs at least one of the lines the developer changed.

Usage (as root, after killtest.py has built the environments):
  python3 step3.py prompts PANDAS_WHATSNEW_DIR INPUT_DIR    write one input file per case
  python3 step3.py grade TRANSCRIPT_DIR INPUT_DIR [case..]  run the tests the agents wrote
"""
import json
import re
import sys
from pathlib import Path

import killtest as k

HERE = Path(__file__).parent
CASES = (2, 3, 5, 8, 11, 13, 14)  # rebuilt and valid in the week-one run
TEST = "test_bitecheck_step3.py"
TEMPLATE = """# Task
Write one pytest test file that catches a pandas bug through this project's own code.

The test must:
- call this project's code, not only pandas,
- FAIL with pandas {bug}, because of the bug below,
- PASS once the bug is gone (pandas {fix}, or a workaround inside the project),
- run offline: no network, no servers, no downloads; create any input data yourself.

It will be saved in the project's root folder and run with pytest on Python {python}.
The project's dependencies are installed.

# The pandas bug (release notes of pandas {fix}, issue {issue})
{note}

# Project: {repo}
{files}
# Answer
Reply with exactly one ```python code block holding the whole test file. No other text.
"""


def release_note(notes, case):
    text = (notes / f"v{case['fix']}.rst").read_text(encoding="utf-8").split("\n")
    at = next(i for i, line in enumerate(text) if re.search(rf":issue:`[^`]*\b{case['issue']}\b", line))
    start, end = at, at + 1
    while start and not text[start].startswith("- ") and text[start - 1].strip():
        start -= 1  # a bullet starts at "- ", a plain paragraph after a blank line
    while end < len(text) and text[end].strip() and not text[end].startswith("- "):
        end += 1
    return plain(" ".join(line.strip() for line in text[start:end]).removeprefix("- "))


def plain(text):
    """Release-note markup as ordinary text."""
    text = re.sub(r":issue:`([^`]+)`", r"GH \1", text)
    return re.sub(r":\w+:`~?([^`]+)`", r"\1", text).replace("``", "`")


def prompts(cases, notes, out):
    out.mkdir(parents=True, exist_ok=True)
    for n in CASES:
        case = cases[n]
        files = ""
        for name in case["workaround_files"]:
            source = k.sh("git", "-C", k.ROOT / "repos" / f"{n:02d}", "show", f"{case['sha']}^:{name}")
            source.check_returncode()
            files += f"## File `{name}`\n```python\n{source.stdout}```\n\n"
        python = "3.7" if case["python"].startswith("/") else case["python"]
        note = release_note(notes, case)
        (out / f"{n:02d}.md").write_text(TEMPLATE.format(
            bug=case["bug"], fix=case["fix"], python=python, issue=case["issue"],
            note=note, repo=case["repo"], files=files))
        print(n, len((out / f"{n:02d}.md").read_text()), "chars |", note)


def transcripts(folder):
    """(tool calls, everything said, call ids) for each agent transcript, oldest first."""
    for path in sorted(folder.glob("agent-*.jsonl"), key=lambda p: p.stat().st_mtime):
        calls, said, ids = [], [], set()
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("type") != "assistant":
                continue
            for block in event["message"]["content"]:
                if block["type"] == "text":
                    said.append(block["text"])
                elif block["type"] == "tool_use":
                    calls.append((block["name"], block["input"]))
                    ids.add(block["id"])
                    said += [v for v in block["input"].values() if isinstance(v, str)]
        yield calls, said, ids


def answers(folder, inputs):
    """Each step-3 agent's code and every tool call it made besides reading its input."""
    found = {}
    for calls, said, _ in transcripts(folder):
        for n in CASES:
            wanted = str(inputs / f"{n:02d}.md")
            if any(name == "Read" and args.get("file_path") == wanted for name, args in calls):
                blocks = re.findall(r"```python\n(.*?)```", "\n".join(said), re.DOTALL)
                other = [f"{name} {args.get('file_path', '')}".strip() for name, args in calls
                         if not (name == "Read" and args.get("file_path") == wanted)
                         and name != "SubagentHandback"]
                found[n] = {"code": blocks[-1] if blocks else None, "other_calls": other}
    return found


def grade(case, test_file):
    n = case["n"]
    case = {**case, "tests": [TEST], "extra_files": {TEST: str(test_file)}}
    earlier = json.loads((HERE / "results" / f"{n:02d}.json").read_text())
    fixed_runs = "fix_build_error" not in earlier and earlier.get("fix_before", {}).get("passed", 0) > 0
    bug, fix = (k.ROOT / "envs" / f"{n:02d}-{side}" for side in ("bug", "fix"))
    before, tail = k.run_tests(case, bug, False)
    after = k.run_tests(case, bug, True)[0]
    fixed = k.run_tests(case, fix, False)[0] if fixed_runs else None
    ran = k.covered(case, bug)
    failing = [t for t, status in before.items() if status in k.FAILED]
    proving = k.caught(before, fixed, after)
    return {"bug_before": k.count(before), "bug_after": k.count(after),
            "fix_before": k.count(fixed) if fixed_runs else "old code cannot run there",
            "fails_on_bug": bool(failing),
            "passes_on_fixed": any(fixed.get(t) == "passed" for t in failing) if fixed_runs else None,
            "passes_with_workaround": any(after.get(t) == "passed" for t in failing),
            "changed_lines_run": ran,
            "proven": bool(proving) and bool(re.match(r"[1-9]\d* of", ran)),
            "tail": tail}


def main(command, first, inputs, *only):
    cases = {c["n"]: c for c in json.loads((HERE / "cases.json").read_text())}
    first, inputs = Path(first), Path(inputs)
    if command == "prompts":
        return prompts(cases, first, inputs)
    (HERE / "step3").mkdir(exist_ok=True)
    path = HERE / "step3" / "results.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    for n, answer in sorted(answers(first, inputs).items()):
        if only and str(n) not in only:
            continue
        test_file = HERE / "step3" / f"{n:02d}_test.py"
        (HERE / "step3" / f"{n:02d}.input.md").write_text((inputs / f"{n:02d}.md").read_text())
        result = {"repo": cases[n]["repo"], "other_calls": answer["other_calls"]}
        if answer["code"] is None:
            result["proven"] = False
            result["tail"] = "the agent returned no code block"
        else:
            test_file.write_text(answer["code"])
            result |= grade(cases[n], test_file)
        results[str(n)] = result
        path.write_text(json.dumps(results, indent=1))
        print(n, json.dumps({a: b for a, b in result.items() if a != "tail"}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
