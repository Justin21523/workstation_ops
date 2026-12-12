"""Query engine (starter — O(N*M) full scan on every query)."""
import re


def search(index, query_str: str, *, mode: str = "and", limit: int = 10) -> list[tuple[str, int]]:
    q_pat = re.compile(r"[a-z0-9_]+")
    stops = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "is"}
    q_terms = [w for w in q_pat.findall(query_str.lower()) if w not in stops and len(w) >= 2]
    if not q_terms:
        return []
    hits = []
    for doc_id, (_raw, doc_tokens) in index.docs.items():
        # Slow O(len(doc_tokens) * len(q_terms)) list counting scan over EVERY document
        counts = [doc_tokens.count(t) for t in q_terms]
        matched = all(c > 0 for c in counts) if mode == "and" else any(c > 0 for c in counts)
        if matched:
            hits.append((doc_id, sum(counts)))
    hits.sort(key=lambda kv: (-kv[1], kv[0]))
    return hits[:limit]
