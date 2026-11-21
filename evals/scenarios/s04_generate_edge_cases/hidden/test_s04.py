import pytest

from timeutil import parse_duration


@pytest.mark.parametrize("text,expected", [
    ("1h30m", 5400), ("45s", 45), ("2h", 7200), ("90m", 5400),
    ("1h30m15s", 5415), ("0s", 0),
])
def test_contoh_valid(text, expected):
    assert parse_duration(text) == expected
    assert isinstance(parse_duration(text), int)


@pytest.mark.parametrize("text", ["", "abc", "10x", "h", "1h30", "30m1h2"])
def test_input_tidak_valid_ditolak_dengan_jelas(text):
    # Input konfigurasi user: diam-diam mengembalikan 0/None berarti timeout 0 detik.
    with pytest.raises(ValueError):
        parse_duration(text)
