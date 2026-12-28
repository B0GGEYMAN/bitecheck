# BiteCheck week-one test, 27 December 2026

The later weeks were tested afterwards: `RESULTS-weeks-2-14.md`, with rules in `RULES-weeks-2-14.md`.
That work measured false alarms and checked current pylife, which this page lists as not done.

## Verdict: carry on

| Rule, set before each test | Result | Meaning |
|---|---|---|
| Fewer than 6 of 10 old projects can be rebuilt: stop | 8 of 10 rebuilt | carry on |
| Existing tests already catch most bugs: stop | caught 2 of the 4 that could be judged | carry on |
| One model call proves 8 in 10: focus on finding the right bug | 5 of 6 | met: writing the test is not the hard part |
| One agent finds the bug in 4 of 6 (added for step 4) | 4 of 6 | met, exactly at the line |

The numbers are tiny. 5 of 6 is consistent with about 44% to 97%, 4 of 6 with about 30% to 90%, and
2 of 4 with about 15% to 85% (95% Wilson intervals).

## The ten cases

Picked by rule: newest first, one per project, the commit changes library code and the project
already had tests. "Missed" means the tests reached the changed lines with the bug present and
nothing failed.

| # | Project | pandas bug | Rebuilt | Existing tests | One model call |
|---|---|---|---|---|---|
| 02 | boschresearch/pylife | 64825 | yes | **caught** (1 test) | **proven** |
| 11 | GAA-UAM/scikit-fda | 42430 | yes | **caught** (8 tests) | **proven** |
| 05 | jurgen-paul/vega-altair. | 55332 | yes | missed | not proven |
| 08 | openmeteo/htimeseries | 11736 | yes | missed (all 88 pass) | **proven** |
| 03 | transport-data/tools | 63876 | yes | can't tell: the only test of that code downloads data | **proven** |
| 13 | Vamshi-Madineni/NVN-BigData2023 | 37280 | yes | can't tell: only tests needing a server stack cover it | **proven** |
| 14 | sacdallago/bio_embeddings | 9435 | buggy side only | invalid case: the old code never hits the bug | passed the written rule, wrongly |
| 09 | xarray-contrib/flox | 47614 | yes | invalid case: the workaround was already there | not run |
| 06 | dials/dials | 52451 | not attempted | bug is Windows-only; needs a C++ stack | not run |
| 07 | zerowinter0/my_arrow | 50140 | not attempted | needs a full Arrow C++ build | not run |

In every rebuilt case a small snippet showed that pandas has the bug on the buggy version, and that
it is gone on the fixed version wherever that installed. That does not show the project hits it:
case 14 did not.

## Step 3: one model call writes the test

One fresh agent per case. It got the pandas release-note entry, the two version numbers and the
file(s) the developer later changed, as they were before the change. It did not get the change, the
project's tests or other files, and could not run anything. The session transcripts show that each
agent read only its own input file.

The rule was written into `step3.py` before any test existed: proven if one test fails on buggy
pandas with the old code, passes with the developer's workaround, passes on fixed pandas (skipped
only where the old code cannot run there), and runs a changed line.

**Rule as written: 6 of 7. After reading each result: 5 of 6.**

- **Case 14 passed only because the fixed-pandas check was skipped.** The project's old call returns
  integer IDs on pandas 1.1.0 and on 1.4.0 (checked directly), so the test fails for a reason
  unrelated to the pandas bug. The agent said as much in the file's own comment.
- **Case 5 is a real miss.** A plain pandas table with a nullable boolean column fails on the old
  code (checked directly), but the agent thought that path never reached the bug and made up a
  stand-in object instead. Its test does not run the changed line. It does pass on fixed pandas, so
  in real use, with no developer workaround to grade against, it would have been accepted as proof.

## Step 4: one agent finds the bug

One fresh agent per valid case. It got the whole project as it was before the workaround, and one
line for every pandas release-note entry published after the version the project runs on, through the
next x.y.0 release: 342 to 890 entries. It could read and search its own folder and run nothing. A
single release's notes would have been too easy: four of them hold only 8 to 23 entries.

The rule, written into `step4.py` before any agent ran: found if one of at most 5 ranked answers names
the entry for the developer's bug, and finding works at 4 of 6 or better.

| # | Project | Entries | Rank of the developer's bug | Its first answer |
|---|---|---|---|---|
| 02 | pylife | 872 | not listed | a different bug, confirmed real |
| 03 | transport-data | 890 | 1 | the developer's |
| 05 | vega-altair | 342 | not listed | a sister entry (nullable numbers), confirmed real |
| 08 | htimeseries | 510 | 2 | the same time shift, under the `read_csv` entry |
| 11 | scikit-fda | 462 | 1 | the developer's |
| 13 | NVN-BigData2023 | 346 | 1 | the developer's |

**By the rule: 4 of 6. First answer is the developer's bug: 3 of 6.**

Judged after seeing the answers, every first answer points to a real defect:

- **pylife, pandas issue 26893.** With pandas 3.0.1 an empty class such as `(0, 0]` counts as
  overlapping, so rebinning returns 0.0 where it should return "no data" (NaN). With 3.1.0 it returns
  NaN. The developer had not worked around it at that commit; current pylife is not checked.
  `step4/02_other_bite_test.py`
- **vega-altair, pandas issue 55069.** A chart of a nullable number column crashes with pandas 2.1.1
  and works with 2.2.2 or with the developer's workaround. `step4/05_other_bite_test.py`

The agents gave 10 answers in all. Seven point to real defects (two of them to the same one) and three
lower-ranked ones are unchecked. Each agent used 75,000 to 260,000 tokens; the largest made about 100
tool calls. The transcripts show that none looked at anything but its own folder and its own saved
search results.

## What this changes in the design

1. **Finding works on projects known to be bitten**, and costs far more than writing the test.
   What it claims about a project with no bug is the main thing still unknown.
2. **No fixed-version run, no proof.** Where the old code cannot run on fixed pandas, report
   "unconfirmed" (case 14). This happens with old projects: flox and bio_embeddings both could not.
3. **Flag tests that build their own stand-in objects** to reach a bug (case 5).
4. **Rebuilding is most of the other work.** Only 2 of the 8 worked with the first recipe (pylife,
   vega-altair). The rest needed some of: packages built from source, Python 3.7 from Anaconda, the
   project's lock file, unzipping the pandas 0.23 wheel by hand, or installing the project itself.
5. **Mined cases need reading.** Two of the ten were bad (09, 14).
6. **Generated tests can judge what existing tests cannot.** Both "can't tell" cases were proven
   offline.
7. **Score by running the test, not by matching the developer's issue number.** Both step-4
   "misses" were real defects.

## Limits

- The sample is far too small to call a rate.
- All six projects in steps 3 and 4 had a known bug. False alarms on projects without one are not
  measured, and finder and test writer were never run as one chain.
- Step 4 searched one release window, not every release since the installed version.
- Cases come from commit messages that name a workaround, so developers had noticed these bugs,
  possibly through their own tests. That could push "caught" up (my judgement, not measured).
- These are public projects and public pandas changes, so the model may have seen them in training.
- I wrote the recipes and fixed the harness while running it. flox's result predates the last two
  harness fixes; it is excluded anyway.
- After the step-3 tests were written I changed one setting so coverage could be measured for case 03
  (the project's own pytest settings blanked it), and I rejected case 14 by reading it.
- Git LFS files in transport-data were not downloaded.

## Safety

The downloaded projects' own code, and the generated tests, ran only as a separate user with no
network and an empty environment. Source-only packages were built the same way. Dependencies came
from PyPI.

## Run it again

Needs root on a throwaway Linux machine with `uv`, `git` and Python with `packaging`. Cases 08 and 14
also need Python 3.7 at `/srv/kill/py37` (Miniconda `py37_4.12.0`, with its `compiler_compat` folder
renamed).

```bash
useradd -m sandbox
```

```bash
python3 killtest.py          # all cases, or: python3 killtest.py 2 11
```

```bash
python3 test_killtest.py     # checks the verdict logic
```

`cases.json` holds the recipes, `results/` one file per case, `logs/` the last runs.

Step 3: `step3/` holds each agent's input, the test it wrote and `results.json`. `step3.py prompts`
rebuilds the inputs from pandas' `doc/source/whatsnew` folder. `step3.py grade` reads the tests from
the agent transcripts, which stay in the session that ran them.

Step 4: `step4.py prepare` builds one folder per case, and `step4.py grade` scores the transcripts.
`step4/results.json` holds every answer. The two extra tests run on the buggy and fixed
environments of cases 02 and 05.
