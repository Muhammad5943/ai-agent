import pytest

from loan import monthly_payment


def test_tanpa_bunga():
    assert monthly_payment(1_200_000, 0, 12) == 100_000.0


def test_kpr_standar():
    assert monthly_payment(10_000_000, 0.12, 12) == 888_487.89


def test_kredit_motor():
    assert monthly_payment(5_000_000, 0.06, 24) == 221_800.00


def test_tenor_nol():
    with pytest.raises(ValueError):
        monthly_payment(1_000_000, 0.1, 0)
