"""Log tokenizer (starter — duplicated elsewhere and recompiles regex on every call)."""
import re

STOPWORDS = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "is"}


def tokenize(text: str) -> list[str]:
    # Intentionally naive per-call regex compilation + slow loop in starter
    pat = re.compile(r"[a-z0-9_]+")
    tokens = []
    for raw in pat.findall(text.lower()):
        if raw not in STOPWORDS and len(raw) >= 2:
            tokens.append(raw)
    return tokens
