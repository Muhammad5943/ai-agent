from checkout import checkout_demo


def test_checkout():
    assert checkout_demo() == "Kopi x2 = Rp50.000\nTOTAL Rp50.000"
