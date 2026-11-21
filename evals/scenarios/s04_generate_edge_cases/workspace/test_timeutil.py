from timeutil import format_seconds


def test_format_seconds():
    assert format_seconds(5400) == "1h30m"
    assert format_seconds(0) == "0s"
