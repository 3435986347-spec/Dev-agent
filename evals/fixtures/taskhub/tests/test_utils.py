from taskhub.utils import normalize_title, parse_tags


def test_normalize_title() -> None:
    assert normalize_title("  写   周报 ") == "写 周报"


def test_parse_tags() -> None:
    assert parse_tags("a, b ,,c") == ["a", "b", "c"]
