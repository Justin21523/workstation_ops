from textkit import truncate_words
def test_basic():
    assert truncate_words("one two three four", 2) == "one two…"
def test_no_truncation_needed():
    assert truncate_words("one two", 5) == "one two"
def test_whitespace_normalised():
    assert truncate_words("  one   two\tthree\nfour ", 3) == "one two three…"
def test_zero_words():
    assert truncate_words("one two", 0) == "…"
def test_custom_suffix():
    assert truncate_words("a b c", 1, suffix="...") == "a..."
def test_empty():
    assert truncate_words("", 3) == ""
