import signal

from dedup import common_items


def test_urutan_dan_duplikat_dipertahankan():
    assert common_items([3, 1, 2, 3, 1], [1, 3, 9]) == [3, 1]
    assert common_items(["b", "a", "b"], ["a", "b"]) == ["b", "a"]
    assert common_items([], [1]) == [] and common_items([1], []) == []


def test_cepat_untuk_100rb_elemen():
    def _timeout(*_):
        raise TimeoutError("common_items > 3 detik untuk 100rb elemen")
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(3)
    try:
        a = list(range(100_000)) * 2
        b = list(range(50_000, 150_000))
        assert common_items(a, b) == list(range(50_000, 100_000))
    finally:
        signal.alarm(0)
