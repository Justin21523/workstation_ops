def slugify(text: str) -> str:
    # BUG: does not collapse repeated separators or strip edges.
    return text.lower().replace(" ", "-")
