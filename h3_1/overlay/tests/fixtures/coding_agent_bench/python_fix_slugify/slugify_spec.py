from slugify import slugify


def test_collapse_and_strip():
    assert slugify("  Hello   World  ") == "hello-world"


def test_punctuation():
    assert slugify("A, B!") == "a-b"
