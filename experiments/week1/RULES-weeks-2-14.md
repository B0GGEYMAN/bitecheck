# Kill tests for weeks 2 to 14: rules set beforehand

Written before any of these ran, except where a row says otherwise. Model calls are fresh agents
standing in for the product's model, as in week one. They get only Read, Grep and Glob.

| Weeks | Test | Stop, or change the plan, if |
|---|---|---|
| 2-4 | T1 case supply: workaround commits that pass a code filter (one per project; a library `.py` changed; tests present; pandas a dependency) | fewer than 50 (30 cases at week one's 6 in 10) |
| 2-4 | T2 baseline 2: every release-note entry naming a function the project calls, on the six cases | it holds the developer's bug in 5 of 6 with 10 entries or fewer: an agent is not needed |
| 5 | T3 finding joined to proving: one writer call per suspect the week-one Finder named | fewer than 3 of 6 cases end with a proven test that is real |
| 5 | T4 false alarms: the whole chain on 5 projects with no known bug | any false `proven`, or more than 1 false warning per project on average |
| 6-9 | T5 retrieval: BM25 over every release after the project's version | the developer's entry is outside the top 200 in 2 or more of 6: keyword search is not enough |
| 6-9 | T6 Reproducer: give a failed writer the error once | rescues none: do not build the loop yet |
| 6-9 | T7 Skeptic: a fresh call judges each warning | rejects under half of the false ones, or any real one |
| 10-11 | T8 cost and time per scan | median over 15 minutes or 500,000 tokens: not fit for a pull-request check |
| 12-14 | T9 Fixer: do the project's own tests still pass on the fixed pandas? (week-one counts were already seen) | new failures in more than 2 of 6 |
| 12-14 | T10 is the pylife find still live on today's pylife? | fact check, no rule |

**How T4's projects are chosen** (written before looking at any): repository search
`pandas language:python stars:30..1000 pushed:>2025-01-01`, most stars first. Keep one if it is not a
fork or a case project, has tests, has at least 5 non-test files importing pandas, allows pandas 2.1.4
(or pins another version, then that one), allows Python 3.11 and needs no torch, tensorflow or
pyspark. Take the first 5 whose environment builds and whose pandas modules import. The Finder gets
the release notes up to the next x.y.0, as in week one. One scan each, no reruns.

**T5b, added after T5 failed** (written before it ran). Vector search with a small embedding model,
BAAI/bge-small-en-v1.5, not the design's Qwen model. One query per non-test function that uses a
pandas name; an entry scores its best cosine similarity over those queries. Also fused with BM25 by
reciprocal rank (k = 60). Same bar: the developer's entry in the top 200 in at least 5 of 6 cases.
v1.5 could not be downloaded here (its file host is blocked), so the run uses the same maker's older
BAAI/bge-small-en, from the embedding library's own Google Storage source. Noted before any ranking.

No kill test: Trigger writer and Investigator (each is kept only if it beats the Finder, which needs
both built), GitHub Action, web view, MCP server, tracing (ordinary engineering).

A "proven" result here uses the build plan's rules: fails on the project's pandas, passes on the
release that lists the fix, runs the suspected function, no stand-ins, no failure that is only a
missing method or argument.
