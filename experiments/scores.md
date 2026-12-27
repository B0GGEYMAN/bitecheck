# Baseline scores (unofficial), 2026-12-27

The two methods that use no model, on the six history cases. **No person has read the cases yet**, so
these are not the scores the plan asks for. `one_call` and `first_version` have not been run.

| case | pandas | `own_tests`: upgrade, run the project's tests | `mentions`: entries naming something called |
|---|---|---|---|
| 02 pylife | 3.0.1 → 3.1.0 | caught (1 test) | has the bug, among 819 |
| 03 transport-data/tools | 3.0.0 → 3.0.1 | missed; partial (79 passed, 76 failed, 28 errors) | has the bug, among 765 |
| 05 vega-altair | 2.1.1 → 2.2.2 | missed (233 passed) | has the bug, among 283 |
| 08 htimeseries | 0.23.4 → 0.24.0 | missed (88 passed) | has the bug, among 301 |
| 11 scikit-fda | 1.3.0 → 1.3.2 | caught (8 tests) | misses the bug; 358 entries |
| 13 NVN-BigData2023 | 1.1.3 → 1.1.4 | missed; partial (37 passed, 4 test modules did not load) | has the bug, among 286 |
| **total** | | **2 of 6** | **5 of 6, 469 entries per project on average** |

- Tests run with no network, one CPU and no project settings (`addopts`). That probably explains part
  of the failures in case 03 and would make `own_tests` look worse than it is; not checked.
- Six cases are far too few to compare methods.
- The bugs are old enough that a current model may remember them.
