"""Kill test T5b: does vector search find the developer's bug where keyword search did not?

Rules: RULES-weeks-2-14.md. Needs its own environment with fastembed and packaging.
Usage (as root): python step8.py PANDAS_WHATSNEW_DIR CACHE_DIR
"""
import ast
import json
import re
import sys
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from packaging.version import Version

import killtest as k
import step4
import step5

HERE = Path(__file__).parent


def chunks(root, names):
    """Source of each non-test function that mentions a pandas name; a whole file if it has none."""
    found = []
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).parts
        if path.is_symlink() or not path.is_file() or {"test", "tests"} & set(parts) or parts[-1].startswith("test_"):
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        texts = [ast.get_source_segment(source, f) for f in functions]
        if not functions and re.search(r"^\s*(import pandas|from pandas)", source, re.MULTILINE):
            texts = [source]
        found += [t for t in texts if t and names & set(re.findall(r"\w+", t))]
    return found


def places(scores, right):
    """Rank of the best right entry, ties counted against us."""
    best = max(s for s, hit in zip(scores, right, strict=True) if hit)
    return int(sum(s >= best for s in scores))


def main(notes, cache):
    notes = Path(notes)
    model = TextEmbedding("BAAI/bge-small-en", cache_dir=cache)
    cases = {c["n"]: c for c in json.loads((HERE / "cases.json").read_text())}
    keyword = json.loads((HERE / "step5" / "rank.json").read_text())
    released = sorted(Version(m[1]) for m in (re.fullmatch(r"v(\d+\.\d+\.\d+)\.rst", p.name)
                      for p in notes.glob("v*.rst")) if m)
    api, vectors, result = step5.api_names(), {}, {}

    def embed(texts):
        new = [t for t in dict.fromkeys(texts) if t not in vectors]
        vectors.update(zip(new, model.embed(new, batch_size=64), strict=True))
        matrix = np.array([vectors[t] for t in texts])
        return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)

    for n in step4.CASES:
        case = cases[n]
        repo = k.ROOT / "repos" / f"{n:02d}"
        names = step5.used_names(repo, api)
        right = step4.pool(case, notes)[2]
        later = [str(v) for v in released if Version(case["bug"]) < v < step5.UNRELEASED]
        everything = [e for v in later for e in step5.raw_entries(notes, v)]
        hits = [bool(issues & right) for issues, _ in everything]
        queries = chunks(repo, names)
        similarity = (embed([step4.step3.plain(t) for _, t in everything]) @ embed(queries).T).max(axis=1)
        words = step5.bm25([step5.tokens(t) for _, t in everything], {x.lower() for x in names})

        fused = np.zeros(len(everything))
        for scores in (similarity, np.array(words)):
            order = np.argsort(-scores, kind="stable")
            fused[order] += 1 / (60 + np.arange(1, len(order) + 1))

        result[n] = {"repo": case["repo"], "entries": len(everything), "queries": len(queries),
                     "rank_keyword": keyword[str(n)]["T5"]["rank_of_developers_bug"],
                     "rank_vector": places(similarity, hits), "rank_fused": places(fused, hits)}
        print(n, json.dumps(result[n]), flush=True)
    (HERE / "step5" / "vectors.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
