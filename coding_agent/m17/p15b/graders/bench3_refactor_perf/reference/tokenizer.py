"""Centralized, single-compile log tokenizer."""
import re

STOPWORDS = frozenset({"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "is"})
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens >=2 chars excluding stopwords."""
    stops = STOPWORDS
    return [tok for tok in _TOKEN_RE.findall(text.lower()) if len(tok) >= 2 and tok not in stops]
