from calc import double, sum_range


def test_sum_range_single() -> None:
    assert sum_range(3, 3) == 3


def test_sum_range_two() -> None:
    assert sum_range(1, 2) == 3


def test_sum_range_negative() -> None:
    assert sum_range(-2, 0) == -3


def test_double() -> None:
    assert double(4) == 8
