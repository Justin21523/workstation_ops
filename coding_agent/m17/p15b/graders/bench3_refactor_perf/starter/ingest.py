"""Batch event ingestion (starter — duplicates regex tokenization logic)."""
import re

_LOCAL_STOPS = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "is"}


def ingest_events(records: list[dict], index) -> int:
    count = 0
    for rec in records:
        doc_id = str(rec["id"])
        text = str(rec.get("title", "")) + " " + str(rec.get("body", ""))
        # Duplicated tokenization instead of sharing tokenizer.tokenize
        toks = [w for w in re.findall(r"[a-z0-9_]+", text.lower()) if w not in _LOCAL_STOPS and len(w) >= 2]
        index.add_document(doc_id, text, toks)
        count += 1
    return count
