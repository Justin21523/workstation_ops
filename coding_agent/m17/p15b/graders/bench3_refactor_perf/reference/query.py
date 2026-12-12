"""Inverted-index query engine with deduplicated term queries and exact TF ranking."""
import heapq
from tokenizer import tokenize


def search(index, query_str: str, *, mode: str = "and", limit: int = 10) -> list[tuple[str, int]]:
    q_terms = tokenize(query_str)
    if not q_terms or limit <= 0:
        return []

    postings = index.postings
    # Keep multiplicity in case query repeats a term (`sum(counts)` matches starter semantics)
    term_lists = []
    for term in q_terms:
        plist = postings.get(term)
        term_lists.append(plist if plist is not None else {})

    if mode == "and":
        if any(not pl for pl in term_lists):
            return []
        ordered = sorted(term_lists, key=len)
        cand_ids = set(ordered[0].keys())
        for pl in ordered[1:]:
            cand_ids.intersection_update(pl.keys())
            if not cand_ids:
                return []
        scored = [(doc_id, sum(pl[doc_id] for pl in term_lists)) for doc_id in cand_ids]
    else:
        scores: dict[str, int] = {}
        for pl in term_lists:
            for doc_id, tf in pl.items():
                scores[doc_id] = scores.get(doc_id, 0) + tf
        if not scores:
            return []
        scored = list(scores.items())

    return heapq.nsmallest(limit, scored, key=lambda kv: (-kv[1], kv[0]))
