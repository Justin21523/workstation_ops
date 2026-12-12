"""Document store (starter — flat list scan without inverted posting lists)."""


class SearchIndex:
    def __init__(self):
        self.docs: dict[str, tuple[str, list[str]]] = {}

    def add_document(self, doc_id: str, raw_text: str, tokens: list[str] | None = None) -> None:
        self.docs[doc_id] = (raw_text, list(tokens or []))

    def __len__(self) -> int:
        return len(self.docs)
