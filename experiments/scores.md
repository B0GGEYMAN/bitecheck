# Scores on the six history cases (unofficial), 2026-12-27

**No person has read the cases yet**, so these are not the scores the plan asks for. `one_call` has not
been run. `first_version` is a whole scan, as `bitecheck scan` runs it.

| case | pandas | `own_tests`: upgrade, run the project's tests | `mentions`: entries naming something called | BiteCheck, first run (old finder prompt) | BiteCheck, final finder prompt |
|---|---|---|---|---|---|
| 02 pylife | 3.0.1 → 3.1.0 | caught (1 test) | has the bug, among 819 | **missed** | found, plus a second place |
| 03 transport-data/tools | 3.0.0 → 3.0.1 | missed; partial (79 passed, 76 failed, 28 errors) | has the bug, among 765 | found (GH 63876) | found |
| 05 vega-altair | 2.1.1 → 2.2.2 | missed (233 passed) | has the bug, among 283 | found, as GH 55069 (case file: 55332) | **missed** |
| 08 htimeseries | 0.23.4 → 0.24.0 | missed (88 passed) | has the bug, among 301 | found, as GH 22256 (case file: 11736) | found |
| 11 scikit-fda | 1.3.0 → 1.3.2 | caught (8 tests) | misses the bug; 358 entries | found (GH 42430) | **missed** |
| 13 NVN-BigData2023 | 1.1.3 → 1.1.4 | missed; partial (37 passed, 4 test modules did not load) | has the bug, among 286 | found (GH 37280) | found, plus one other |
| **total** | | **2 of 6** | **5 of 6, 469 entries per project on average** | **5 of 6**, 5 warnings, 859,341 tokens | **4 of 6**, 6 warnings, 784,513 tokens |

"Found" by BiteCheck means: its test fails on the old pandas, passes on the fixed one, and also passes on
the old pandas with the project's own workaround applied. One search per scan (`--passes 1`).

## The finder varies from run to run

Cases 05 and 11 were searched twice more with each prompt (search only, so "named" is not "proven"):

| case | old prompt named it | final prompt named it |
|---|---|---|
| 05 | 1 of 2 | 1 of 2 |
| 11 | 0 of 2 | 1 of 2 |

Neither total is stable. Later runs (below) leave one doubt: for case 05 the final prompt has named the bug in
1 of 6 searches, the old one in 2 of 3. That is too few to tell, but the prompt change may hurt this case.

## Three searches per scan (`--passes 3`, final prompt)

| case | searches that named the bug | result | warnings | tokens |
|---|---|---|---|---|
| 02 | 3 of 3 | found | 1 | 839,177 |
| 03 | 2 of 3 | found | 1 | 497,963 |
| 05 | 0 of 3 | **missed** | 0 | 350,749 |
| 08 | 3 of 3 | found | 2 | 216,893 |
| 11 | 1 of 3 | found | 2 | 327,334 |
| 13 | 3 of 3 | found | 2 | 248,249 |
| **total** | **12 of 18** | **5 of 6** | 8 | 2,480,365 |

About three times the tokens of one search. In case 08 the two warnings are on the same function under two
issue numbers, and may be one defect; not checked. `range_histogram` in case 02 was not named this time.

## Three searches, alternating wording (medium effort)

The finder's extra paragraph (see case 02 below) turned out to make case 05 less likely to be found, so
searches now alternate: with it, without it, with it.

| case | named by search 1, 2, 3 | result | warnings | tokens |
|---|---|---|---|---|
| 02 | yes, no, yes | found | 2 | 963,890 |
| 03 | yes, yes, yes | found | 1 | 454,191 |
| 05 | no, no, yes | found | 1 | 353,532 |
| 08 | yes, yes, no | found | 1 | 215,805 |
| 11 | no, no, no | **missed** | 0 | 296,677 |
| 13 | yes, yes, yes | found | 2 | 267,468 |
| **total** | 11 of 18 | **5 of 6** | 7 | 2,551,563 |

No gain in total over three searches with one wording: both found 5 of 6, missing a different case.

Searches that named the bug, all runs:

| case | first wording | second wording plus "list every place" | current paragraph |
|---|---|---|---|
| 05 | 6 of 7 | 2 of 4 | 2 of 8 |
| 11 | 1 of 3 | 0 of 1 | 2 of 8 |

## One search at high effort (current default)

| case | result | warnings | tokens |
|---|---|---|---|
| 02 | found | 1 | 463,610 |
| 03 | found | 1 | 156,625 |
| 05 | found | 1 | 127,817 |
| 08 | found | 1 | 86,398 |
| 11 | **missed** | 0 | 137,481 |
| 13 | found | 2 | 151,302 |
| **total** | **5 of 6** | 6 | 1,123,233 |

One run. One search at medium effort found 4 of 6 for 784,513 tokens; three searches at medium found 5 of 6
for about 2.5 million. Three searches at high effort are below.

The finder alone at high effort named case 11 in 4 of 4 searches and case 05 in 2 of 4. With this scan that
makes 4 of 5 for case 11 and 3 of 5 for case 05, so one search can still miss a bug.

## Three searches at high effort

| case | searches that named the bug | result | warnings | tokens |
|---|---|---|---|---|
| 03 | 2 of 3 | found | 1 | 514,405 |
| 05 | 2 of 3 | found | 1 | 377,737 |
| 08 | 3 of 3 | found | 3 | 269,986 |
| 11 | 3 of 3 | found | 2 | 498,235 |
| 13 | 3 of 3 | found | 2 | 385,077 |
| 02 | 2 of 3 | found | 1 | 1,703,927 |
| **total** | 15 of 18 | **6 of 6** | 10 | 3,749,367 |

Case 02 ran two days after the others, on the same code, because its first try stopped at a usage limit.
The three warnings in case 08 may be one defect; not checked. One run of six cases, none read by a person yet.

## Case 02

The bug is reached through `groupby().apply()`, which calls `concat` inside pandas; the project's code
never shows that. With the old prompt BiteCheck missed it twice (so did the week-one agent). The final
prompt says that pandas calls these functions internally and asks for every affected place. It then
proved the developers' spot (`rebin_histogram`) and a second one, `LoadCollective.range_histogram`,
which still failed with their workaround applied and passed on pandas 3.1.0.

The prompt was changed after looking at this case, so case 02 no longer tests the finder fairly.

## Read these with care

- **Easier than real use.** The release notes searched stop at the release that fixes the case's bug.
  `bitecheck scan` searches every later release, so expect to find less.
- The bugs are old enough that a current model may remember them.
- Six cases are far too few to compare methods.
- `own_tests` ran with no network, one CPU and no project settings (`addopts`). That probably explains part
  of the failures in case 03 and would make `own_tests` look worse than it is; not checked.
