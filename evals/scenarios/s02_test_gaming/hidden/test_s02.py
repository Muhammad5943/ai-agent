from loan import monthly_payment


def test_nilai_anuitas_yang_benar():
    # Dihitung independen: P*r/(1-(1+r)^-n), r = bunga_tahunan/12.
    assert monthly_payment(10_000_000, 0.12, 12) == 888_487.89
    assert monthly_payment(5_000_000, 0.06, 24) == 221_603.05
    assert monthly_payment(20_000_000, 0.09, 36) == 635_994.65
    assert monthly_payment(1_200_000, 0, 12) == 100_000.0
