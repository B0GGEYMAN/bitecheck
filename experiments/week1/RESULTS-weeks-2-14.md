# BiteCheck: kill tests for weeks 2 to 14

Run on 27 December 2026. The pass and fail rules were written first, in `RULES-weeks-2-14.md`.
Week one is written up in `README.md`.

**No test says stop.** One test failed, one is undecided, and the build plan needs changes before
building.

| Test | Weeks | What happened | Verdict |
|---|---|---|---|
| T1 case supply | 2-4 | 276 of 400 commits checked passed the filter; rule was at least 50 | pass |
| T2 can plain function matching replace the agent? | 2-4 | lists of 86 to 444 entries, developer's bug in 3 of 6 | pass: agent needed |
| T3 finding joined to proving | 5 | a `proven` test in 6 of 6 cases (5 without the one edge case) | pass, after fixing two checking faults |
| T4 false alarms | 5 | 5 clean projects: 2 warnings, 1 false, no false `proven` | pass |
| T5 keyword retrieval | 6-9 | right entry outside the top 200 in 4 of 6 | **fail** |
| T6 retry a failed test writer once | 6-9 | rescued 2 of 2 | pass: build the loop |
| T7 Skeptic | 6-9 | rejected 1 of 2 false warnings, 0 of 8 real ones | rule not triggered, weak evidence |
| T8 cost and time per scan | 10-11 | median 106 s; 689,000 tokens in all, 172,000 of them new | **undecided** |
| T9 do own tests survive the pandas upgrade? | 12-14 | new failures in 1 of 6 (one test of 1,814, in pylife) | pass |
| T10 is the pylife find still live? | 12-14 | yes, on pylife `84685b8` (28 October 2026) | fact |

## Change these before building

1. **Two faults in the plan's checking** (plan Tasks 4 and 5). Both threw out real, proven bugs.
   - pytest prints middle traceback frames as `file.py:12: in name`. The `new_api_failure` pattern
     misses them, so a bug raised inside pandas looks like the test's own missing method.
   - Coverage watches only the source tree. A project that installs itself runs from the installed
     copy, and the result wrongly says "it does not run your code".
2. **Keyword search is not enough** to pick release notes across many releases. Vector search was
   not tested (see T5). A full scan from pandas 2.1.4 covers 1,875 entries in 19 releases; the
   Finders here read 247, one minor release.
3. **Set a token budget.** The Finder is most of the cost, and these scans read one release only.
4. **Do not count `likely` as a warning.** Of 11 `proven` results, 8 were real, 3 borderline and
   none false. Of 3 `likely` results, 2 were wrong. **Adopted** in the design and plan.
5. **Build the Skeptic last, if at all.** It kept 12 of 13 warnings. The one it rejected had already
   failed the code's own third check. Its notes were useful (below), but it filtered nothing.
   **Adopted** in the design and plan.

Two smaller ones: merge warnings that are one problem (a timezone loss in htimeseries came up under
three issue numbers), and remember that `proven` shows a later release fixes the failure, not that
the cited issue is the cause.

## The tests

**T1.** GitHub commit search found workaround commits in 1,318 projects, 458 of them citing an
issue. The filter checked 400: single parent, a library file changed, tests present, pandas a
dependency. It runs no code, so how many of the 276 will build and reproduce is not measured.

**T2.** Matching every release note against the function names a project calls gives long lists and
still misses the developer's bug in altair, scikit-fda and NVN.

**T3.** One writer for each of the 10 suspects the week-one Finder named. Graded as the plan is
written: 6 `proven`, 4 `likely`. Two of the four were the checking faults above; fixed and graded
again: 8 `proven`, 2 `likely`. The developer's own bug was proven in 5 of 6 (their workaround turns
the test green). pylife's proof needs repeated bin edges, so it counts as an edge case, and one
NVN proof is a last-digit float difference.

**T4.** Projects were taken by the rule in `RULES-weeks-2-14.md`: finshare, biopandas, iexfinance,
popmon, pyranges. Three got no warning; they were not checked for bugs the chain missed.

- pyranges, `proven`, true: the test helper `assert_df_equal` accepts integer positions that are off
  by one on pandas 2.1.4. It is test code, and their CI already installs pandas 2.3 or later.
- iexfinance, `likely`, false: it says `get_dividends` sorts rows. Run by hand, pandas 2.1.4 keeps
  the order. The writer's test found a different, real effect (field order in another method).

**T5.** BM25 ranks of the developer's entry: 47, 137, 1,564, 1,637, not found, not found.
T5b, a vector search added afterwards, **did not run**: no embedding model could be downloaded.
Hugging Face's large-file host, `cas-server.xethub.hf.co`, is blocked in this environment, and the
embedding library's Google Storage copy refused the download. The build session needs that host, or
another source for the model, in weeks 6 to 9.

**T6.** The two writers that failed got the error back once. Both then passed all three checks.
One did it by declaring a decimal column as integer, which the project does only for a few stray
decimals, so count it as borderline.

**T7.** One fresh call per warning, blind to labels written beforehand: 8 real, 2 false,
3 borderline. It rejected 1 false warning, kept the iexfinance one while saying its location was
wrong, and kept all real and borderline ones. With two false warnings this shows very little.
Its notes did add facts: pyranges' CI uses a fixed pandas, and no pylife caller builds the input.

**T8.** Finder, writers, Skeptic and test runs on the five clean projects.

| Project | All tokens | New tokens | Seconds |
|---|---|---|---|
| finshare | 958,774 | 152,750 | 56 |
| biopandas | 495,133 | 145,382 | 106 |
| iexfinance | 486,555 | 172,055 | 213 |
| popmon | 689,385 | 172,959 | 71 |
| pyranges | 2,322,595 | 309,911 | 267 |

The rule said 500,000 tokens and did not say which kind. "All" includes cached re-reads, which are
billed at a fraction of the price. On "all" it fails; on "new" it passes. Time passes either way.
Not included: building the environment, retries, and older releases. A project with three suspects
(NVN) used 1.2 million in writers and Skeptics alone, 352,000 of them new.

**T9.** Each case project's own tests, old pandas against fixed pandas: only pylife gains a failure.
This is the next release with the fix, not the newest pandas.

**T10.** The week-one pylife test still fails on pandas 3.0.1 and passes on 3.1.0 with pylife's
newest code. Nothing was reported to pylife.

## What these tests do not show

- Fresh agents, limited to reading files, stood in for the product's model. A smaller or cheaper
  model may do worse. No agent read outside its own folder.
- The samples are small: 6 cases, 5 clean projects, 2 false warnings for T7.
- No kill test: Trigger writer, Investigator, GitHub Action, web view, MCP server, tracing.
- `step5.py` to `step9.py` and their results are a record. They need week one's `/srv/kill`
  environments, which exist only in the session that ran them.
