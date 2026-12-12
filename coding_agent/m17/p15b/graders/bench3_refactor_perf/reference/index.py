"""Inverted posting-list index supporting fast term-frequency lookup and clean updates."""
from collections import Counter, defaultdict
from tokenizer import tokenize


class SearchIndex:
    def __init__(self):
        self.docs: dict[str, tuple[str, list[str]]] = {}
        self.postings: dict[str, dict[str, int]] = defaultdict(dict)

    def add_document(self, doc_id: str, raw_text: str, tokens: list[str] | None = None) -> None:
        if doc_id in self.docs:
            _, prev_tokens = self.docs[doc_id]
            for term in set(prev_tokens):
                plist = self.postings.get(term)
                if plist is not None:
                    plist.pop(doc_id, None)
                    if not plist:
                        del self.postings[term]
        toks = list(tokens) if tokens is not None else tokenize(raw_text)
        self.docs[doc_id] = (raw_text, toks)
        for term, tf in Counter(toks).items():
            self.postings[term][doc_id] = tf

    def __len__(self) -> int:
        return len(self.docs)
