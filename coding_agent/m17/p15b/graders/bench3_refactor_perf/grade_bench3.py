#!/usr/bin/env python3
"""Host-immutable grader for Bench 3: Cross-file Refactor + Performance Benchmark."""
import argparse
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time


def _purge_modules():
    for name in ("tokenizer", "ingest", "index", "query"):
        sys.modules.pop(name, None)


def _reference_linear_search(docs: dict[str, tuple[str, list[str]]], query_str: str, mode: str, limit: int):
    stops = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "is"}
    q_terms = [w for w in re.findall(r"[a-z0-9_]+", query_str.lower()) if w not in stops and len(w) >= 2]
    if not q_terms or limit <= 0:
        return []
    hits = []
    for doc_id, (_raw, toks) in docs.items():
        counts = [toks.count(t) for t in q_terms]
        ok = all(c > 0 for c in counts) if mode == "and" else any(c > 0 for c in counts)
        if ok:
            hits.append((doc_id, sum(counts)))
    hits.sort(key=lambda kv: (-kv[1], kv[0]))
    return hits[:limit]


def grade_repo(repo_dir: str) -> dict:
    failures = []
    checks = {}
    repo_dir = os.path.abspath(repo_dir)
    req_files = ("tokenizer.py", "ingest.py", "index.py", "query.py")
    for req in req_files:
        if not os.path.isfile(os.path.join(repo_dir, req)):
            failures.append(f"missing required module: {req}")
    if failures:
        return {"passed": False, "failures": failures, "checks": checks}

    # Structural check: no duplicated regex pattern in ingest.py or query.py (must import tokenizer)
    for mod_name in ("ingest.py", "query.py"):
        src = open(os.path.join(repo_dir, mod_name), encoding="utf-8").read()
        if "re.findall" in src or "re.compile" in src:
            failures.append(f"{mod_name} still duplicates regex tokenization instead of reusing tokenizer.tokenize")
        if "tokenizer" not in src:
            failures.append(f"{mod_name} does not import from tokenizer")

    _purge_modules()
    sys.path.insert(0, repo_dir)
    try:
        import tokenizer
        import ingest
        import index
        import query
    except Exception as ex:
        return {"passed": False, "failures": [f"import error: {ex}"], "checks": checks}
    finally:
        if sys.path and sys.path[0] == repo_dir:
            sys.path.pop(0)

    # 1. Edge cases & functional equivalence against linear oracle
    idx = index.SearchIndex()
    sample = [
        {"id": "d1", "title": "CUDA Out Of Memory", "body": "gpu llama_server failed with cuda error error"},
        {"id": "d2", "title": "Trace UI Diff", "body": "sidecar trace ui added diff rendering and fast cache"},
        {"id": "d3", "title": "GPU Memory Allocation", "body": "amd rocm gpu lease check passed without error"},
        {"id": "d4", "title": "Unit Test Report", "body": "pytest tracebuf passed 27 tests on the fast lane"},
    ]
    n_ing = ingest.ingest_events(sample, idx)
    if n_ing != len(sample) or len(idx) != len(sample):
        failures.append(f"ingest count mismatch: n_ing={n_ing}, len(idx)={len(idx)}")

    for q, mode in [("gpu error", "and"), ("gpu diff", "or"), ("gpu", "and"), ("the and or a", "and"), ("cuda cuda", "and")]:
        got = query.search(idx, q, mode=mode, limit=5)
        exp = _reference_linear_search(idx.docs, q, mode, 5)
        if got != exp:
            failures.append(f"query({q!r}, mode={mode})={got} != expected {exp}")

    # Update existing document id cleanly
    ingest.ingest_events([{"id": "d1", "title": "Recovered", "body": "clean healthy status"}], idx)
    if query.search(idx, "cuda", mode="and") != []:
        failures.append("re-ingesting existing doc_id d1 left stale posting for 'cuda'")

    # 2. Deterministic synthetic corpus performance benchmark (N=6000 docs, 150 queries)
    rng = random.Random(20261212)
    vocab = [f"term_{i:03d}" for i in range(400)] + ["gpu", "llama", "trace", "godot", "async", "kernel", "timeout", "pytest"]
    big_records = []
    for doc_i in range(6000):
        words = [rng.choice(vocab) for _ in range(28)]
        big_records.append({"id": f"doc_{doc_i:05d}", "title": " ".join(words[:5]), "body": " ".join(words[5:])})

    big_idx = index.SearchIndex()
    t0 = time.perf_counter()
    ingest.ingest_events(big_records, big_idx)
    t_ingest = time.perf_counter() - t0

    queries = [("gpu trace", "and"), ("term_010 term_020", "and"), ("godot kernel", "or"), ("term_001 timeout", "and"), ("llama pytest", "or")] * 30
    t1 = time.perf_counter()
    results_sample = []
    for q, m in queries:
        res = query.search(big_idx, q, mode=m, limit=10)
        results_sample.append((q, m, res))
    t_query = time.perf_counter() - t1

    # Cross-check first 5 benchmark query answers with oracle
    for q, m, got in results_sample[:5]:
        exp = _reference_linear_search(big_idx.docs, q, m, 10)
        if got != exp:
            failures.append(f"benchmark semantic mismatch for ({q!r}, {m}): {got} != {exp}")

    checks["perf"] = {
        "docs": len(big_idx),
        "queries": len(queries),
        "ingest_s": round(t_ingest, 4),
        "query_s": round(t_query, 4),
        "budget_query_s": 0.10,
    }
    if t_query > 0.10:
        failures.append(f"query benchmark too slow: {t_query:.4f}s > 0.10s budget (needs inverted index)")
    if not hasattr(big_idx, "postings"):
        failures.append("SearchIndex missing inverted 'postings' structure")

    return {"passed": len(failures) == 0, "failures": failures, "checks": checks}


def selftest() -> int:
    here = os.path.dirname(os.path.realpath(__file__))
    with tempfile.TemporaryDirectory(prefix="bench3_selftest_") as tmp:
        starter_dst = os.path.join(tmp, "starter")
        ref_dst = os.path.join(tmp, "reference")
        shutil.copytree(os.path.join(here, "starter"), starter_dst)
        shutil.copytree(os.path.join(here, "reference"), ref_dst)

        res_bad = grade_repo(starter_dst)
        res_good = grade_repo(ref_dst)
        out = {"bench": "bench3_refactor_perf", "starter": res_bad, "reference": res_good}
        print(json.dumps(out, indent=2))
        ok = (not res_bad["passed"]) and res_good["passed"]
        return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(selftest())
    if not a.repo:
        ap.error("provide --repo or --selftest")
    res = grade_repo(a.repo)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["passed"] else 1)


if __name__ == "__main__":
    main()
