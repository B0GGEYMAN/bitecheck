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

So the drop from 5 to 4 is not the prompt change; neither total is stable. `bitecheck scan --passes N`
searches N times and tests everything any search names. It has not been scored.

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
