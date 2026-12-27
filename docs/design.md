> Update 2026-12-27: the models are Claude only. The open-model choices and the BITECHECK_BASE_URL, BITECHECK_API_KEY and BITECHECK_THINKING settings below are superseded.

# BiteCheck: which known bugs will hit your code?

Design, 27 December 2026, updated the same day with the week-one results. BiteCheck itself is not
built; only the test scripts exist.

## The idea

BiteCheck reads a Python project, finds the known bugs in the library versions it uses, works out
which of them the project's own code can trigger, and **proves it with a failing test**.

Security scanners already flag security holes. Ordinary bugs (wrong numbers, crashes, lost data) are
usually found after they hurt, and then someone writes a workaround.

**User:** a developer or small team that depends on fast-moving data libraries. Start with one
library, **pandas**. Add others only after it works.

An illustration with a made-up bug, not a real result:

```
$ bitecheck scan .
pandas 3.0.2: 2 proven, 1 likely, 14 not reached, 3 unknown

PROVEN  pandas#NNNNN  wrong sum from groupby        fixed in 3.1.0
  your code   yourpkg/report.py:42
  test        bitecheck_tests/test_NNNNN.py   fails on 3.0.2, passes on 3.1.0
```

## Goals and limits

**Goals:** find real hits, prove them, raise few false alarms, and measure all three.

**Not doing:** security vulnerabilities, predicting what an upgrade will break, hunting unknown bugs,
languages other than Python, filing issues automatically.

**It never says "safe".** The answers are *proven*, *reproduced* (no fixed-version run), *likely*
(the path matches but no test), *not reached* and *unknown*. Only *proven* and *reproduced* count as warnings. *Likely* results are
listed apart, as not confirmed.

## What "proven" means

For a bug that has been fixed, a test counts only if all three hold. Code checks them, not a model.

1. It runs through your code (checked with `coverage.py`).
2. It **fails** on the buggy library version.
3. The same test **passes** on the fixed version, with your code unchanged.

If the bug is still open, or your code cannot run on the fixed version, the third check is impossible
and the best answer is *reproduced*, which is weaker. In week one such a test failed for a reason
that had nothing to do with pandas, so *reproduced* results get the Skeptic's check too. The Skeptic is built
last, so until then they are warnings that nothing has checked.

The three checks are not enough on their own: one test reached a bug through a stand-in object it had
made up. The report flags every test that defines stand-ins or patches anything, and the result drops
to *likely*. Once the Skeptic exists, it can raise the result again by showing your code really
receives such input.

A proof shows that your function gives a wrong result **for that input**. It does not show your
program ever receives that input. The report prints the input so you can judge.

## How a scan works

**First version**, the two halves week one measured:

```
your code + release-note lines after your version -> at most 5 suspects   (Finder, one agent)
each suspect + the file it points to              -> a test               (one model call)
the test on your version and the fixed version    -> proven or not        (code)
```

**Full version.** Each stage is added only if it beats the first version:

```
your code -> which library functions you call            (code)
          -> bug reports for your version and those      (retrieval, reranker)
          -> "breaks when X" for each                    (Trigger writer)
          -> can your code reach X?                      (Investigator, one per bug, in parallel)
          -> write and run a test                        (Reproducer)
          -> try to knock it down                        (Skeptic, built last)
          -> suggest an upgrade or a workaround          (Fixer)
```

Cheap filters run before any expensive agent. "Breaks when X" is the same for every user of a bug,
so it is computed once and cached.

## Agents

| Agent | Job | Tools | Keep it only if |
|---|---|---|---|
| Finder | read the project and the bug list, name at most 5 bugs that hit it | read and search files | always: it is the first version |
| Trigger writer (one call, not a loop) | turn a bug report into function, arguments and data conditions, quoting the sentence | bug report, past workarounds | it improves what the Finder or Investigator finds |
| Investigator | decide whether your code can reach those conditions | read files, find callers, look up types, read library source | it beats the Finder on hits, false alarms or cost |
| Reproducer | write a test through your code; read the error; try again | sandbox, `pytest`, coverage | it proves more bugs than one call, which proved 5 of 6 |
| Skeptic (built last) | check the failure is the reported symptom and the input is believable | run variants, read your callers and tests | it removes false alarms without losing real hits |
| Fixer | propose a version pin or a code change | past workarounds, sandbox | the failing test then passes and your own tests still do |

LangGraph runs the graph. Every agent has a step limit, and every scan has a cost limit.

## Retrieval

In week one the Finder got one release window as a flat list of 342 to 890 lines. A real scan covers
every release after your version, which for an old pin is thousands of lines. That is where retrieval
earns its place: it shortlists the list before the Finder or Investigator reads it. Measure how often
the right bug survives the shortlist, and what it saves.

| Collection | Contents | Search |
|---|---|---|
| Bug index | first: release-note lines (fixed bugs only). Later: pandas issues and comments, with dates, which adds open bugs | keyword plus vectors in Postgres, then reranker; filtered by version and date |
| Fixed-in table | issue number to release, parsed from release notes | SQL |
| Past workarounds | other projects' workaround commits and comments | same hybrid search |
| Your code | functions and calls, from Python's `ast` (add `jedi` if type lookup is needed) | symbol lookup and vectors |
| Library source | the exact installed version | symbol lookup, no vectors |

## Stack and scale

Python, LangGraph, Postgres with pgvector, Docker for the sandbox, `uv` to build environments,
`pytest` and `coverage.py`, the GitHub and PyPI APIs, FastAPI, Langfuse, Inspect AI.

Release notes ship with the pandas source, so the first index needs no GitHub calls. GitHub limits
request rates (I hit the limit today), so when issues are added, copy them into Postgres once, update
them slowly, and serve every scan from that copy. The bug index and triggers are shared by all users.
Each bug is investigated independently, so a queue can spread them across workers.

**Cost is the number to watch.** The Finder used 75,000 to 260,000 tokens per project on one release
window.

**Hugging Face tasks:** feature extraction (`Qwen/Qwen3-Embedding-0.6B`), text ranking
(`Qwen/Qwen3-Reranker-0.6B`) and text generation. Start the single calls on `Qwen/Qwen3.5-4B`. Run
the agent loops on a stronger tool-calling model, either hosted or `Qwen/Qwen3.5-27B` on a rented
GPU; choose by evaluation. These four are tagged Apache-2.0 on Hugging Face. None of them has been
run. The week-one tests used a large hosted model, so expect smaller open models to score
differently, probably lower.

**Ways to use it:** command line first, then a GitHub Action that comments when a pull request changes
a dependency, then a small web view and an MCP server.

## Safety

The tests are written by a model from issue text that anyone can post, and they run other people's
code. So:

- Tests run in a container with no network, no secrets, a non-root user and time and memory limits.
- Installing happens in a separate throwaway container, from prebuilt wheels where possible. Old
  packages that ship only source are built inside the sandbox, offline.
- Agents get no shell and no network on the host. They open only the scanned project and its
  installed libraries, run code only through the test sandbox, and every file they open is logged.
- Nothing is posted upstream without a person checking it. Maintainers already get too many weak
  machine-written reports.

## How to prove it works

**Real cases from history.** A project's commit that adds a workaround for a pandas bug gives:

- the code just before it, where BiteCheck **should warn**;
- the commit itself, with the same buggy pandas, where BiteCheck's failing test **should turn
  green**. The developer's own fix grades the test, even for bugs that are still open.

Check each case by hand first: the old code must fail through its own functions. Two of the ten
week-one commits were not real cases. In one the workaround was already there, and in the other the
old code never hit the bug.

What I measured on GitHub today, by text matching. Only week one's ten have been looked at.

| Source | Found |
|---|---|
| Commit search, 500 results | 162 distinct messages, 50 naming a pandas issue next to "workaround" |
| Code search, 100 results | 58 project and issue pairs across 57 projects (39,808 raw matches in all) |

My earlier figure of 768 pull requests was mostly automatic version bumps; 114 remain after removing
the two main bots. Aim for **30 to 50 hand-checked cases**. With 40, a result of 50% carries about
15 points of uncertainty either way (95%, my calculation).

**Reproduction cases** come from release notes. The pandas 3.1.0 notes (22 October 2026) have 819
lines citing an issue, not all of them bugs.

**Four baselines the full version must beat:**

1. Upgrade pandas and run the project's own tests. No AI at all.
2. Warn on every bug that mentions a function you call.
3. One model call given the bug report and the file.
4. The first version: one Finder agent over the flat list, then one call per suspect.

**Report:** share of cases warned, share of tests that turn green on the developer's fix, false alarms
(every warning on 10 projects, checked by hand), cost and time per scan, and results with each agent
switched off.

**Score a warning by running its test**, not by matching the developer's issue number. Both times the
Finder missed the developer's bug in week one, it had named a different real one.

**Avoid cheating:**

- Rewind the index to the date of the case: no later comments and not that case's workaround. A
  release-note line is the exception, since it only exists once the bug is fixed.
- Report bugs filed after the model's release separately, since older ones may be memorised.
- Keep a set of projects sealed until the end.

## Week one: results

Ten workaround commits, one per project.

| Question | Rule set beforehand | Result |
|---|---|---|
| Can old projects be rebuilt? | below 6 of 10, find easier cases | 8 of 10, only 2 with the first recipe |
| Do the project's own tests already catch the bug? | stop if they catch most | 2 of the 4 that could be judged |
| Can one model call prove a known bug? | at 8 in 10, work on finding | 5 of 6, given the bug and the file |
| Can one agent find the bug? (added later) | 4 of 6 in its top 5 | 4 of 6, exactly at the line |

No stop rule was hit. Build the simple chain first.

What this does **not** show:

- Six cases are too few for a rate.
- All six projects had a known bug, so **false alarms on a clean project are unmeasured**. This is
  the largest open risk.
- Finding and proving were measured separately, never joined.
- These are public projects, so the model may have seen the fixes.

One find worth having: with pandas 3.0.1, pylife returns 0.0 where it should return "no data" for an
empty bin (pandas issue 26893). The developer had not worked around it at the commit tested. Today's
pylife is not checked.

Full record: `/home/user/bitecheck-killtest/README.md`.

## Weeks 2 to 14: kill tests

Run on 27 December 2026, with rules set beforehand. Full results:
`bitecheck-killtest/RESULTS-weeks-2-14.md`. No test said stop.

- **Keyword search failed.** The right release note was outside the top 200 in 4 of 6 cases. The
  vector half of the retrieval below is still untested: the embedding model could not be downloaded
  (the build environment needs `cas-server.xethub.hf.co`, or another source for the model).
- **Token cost is undecided.** The median scan of a clean project took 689,000 tokens with cached
  re-reads, 172,000 without, against a limit of 500,000, on one release window only.
- **Proofs held up.** A `proven` test in 6 of 6 cases; none of 11 `proven` results was false.
  Both false warnings were `likely`.
- **The Skeptic filtered nothing** that code had not already marked, on only two false warnings.

Decided after these tests: `likely` does not count as a warning, and the Skeptic is built last.

## Plan

| Weeks, part-time | Deliver | Number you can quote |
|---|---|---|
| 1 (done) | kill test | no stop rule hit |
| 2-4 | case collection, environment builder, baselines 1 to 3 | baseline scores |
| 5 | the first version end to end, run on 10 projects with no known bug | false alarms, cost per scan |
| 6-9 | retrieval, Trigger writer, Investigator, Reproducer | cases warned and proven |
| 10-11 | GitHub Action, web view, tracing, deployment | cost and time per scan |
| 12-14 | Fixer, MCP server, run on real projects, write-up, then the Skeptic if time is left | fixes that turn tests green |

This is past three months; the weeks are my judgement. Cut in this order: Skeptic, MCP server, Fixer, web view.
From week 5 there is something that works end to end, so a late cut still leaves a product. The
biggest risks are false alarms, not yet measured, and rebuilding old projects, which was most of the
work in week one.

## Closest work

- [VulTrigger](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7275148): agents write tests showing
  a library's **security hole** can be triggered from an application. Same shape, different bugs.
- [Ma and others, ICSE 2020](https://2020.icse-conferences.org/details/icse-2020-papers/115/Impact-Analysis-of-Cross-Project-Bugs-on-Software-Ecosystems):
  asked which downstream code an upstream bug reaches, using constraint solving, on 31 bugs.
- [Infield](https://thenewstack.io/ai-assisted-dependency-updates-without-breaking-things/): a
  commercial tool that reads changelogs and issues to plan upgrades.
- Writing a test from an issue **inside the same project** is well studied (SWT-Bench, from general
  knowledge). The Reproducer alone is not new. Going through *your* code is the difference.

I found no tool that does this for ordinary bugs. That is the result of some searches, not proof.

## Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| Match bug reports to your function calls and let a model judge | cheap and quick; many false alarms, no proof | kept only as a baseline |
| One agent reads the project and the release notes, one call writes each test | little to build; found 4 of 6; cost grows with the list; false alarms unknown | first version, then the baseline to beat |
| Agents that prove each hit with a test | most to build; slow environment setup | **picked**, grown from the row above one measured stage at a time |
| Upgrade and run your tests | no AI; misses whatever your tests miss | kept only as a baseline |

## Left to decide while building

Chunk sizes, how many bugs to retrieve, step and cost limits, prompts, the agent model and which
projects to use for the false-alarm test.
