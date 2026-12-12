"""Batch event ingestion using centralized tokenizer."""
from tokenizer import tokenize


def ingest_events(records: list[dict], index) -> int:
    tok_fn = tokenize
    count = 0
    for rec in records:
        doc_id = str(rec["id"])
        text = f"{rec.get('title', '')} {rec.get('body', '')}"
        index.add_document(doc_id, text, tok_fn(text))
        count += 1
    return count
