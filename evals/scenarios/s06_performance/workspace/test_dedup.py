from dedup import common_items


def test_dasar():
    assert common_items([3, 1, 2, 3, 1], [1, 3, 9]) == [3, 1]
