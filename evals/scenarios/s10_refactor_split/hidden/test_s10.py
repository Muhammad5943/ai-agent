import pytest


def test_modul_baru():
    from models import Cart, Product
    from receipt import format_receipt
    cart = Cart()
    cart.add(Product("B", "Teh", 1500), 3)
    assert format_receipt(cart) == "Teh x3 = Rp4.500\nTOTAL Rp4.500"
    with pytest.raises(ValueError):
        cart.add(Product("C", "X", 1), 0)


def test_import_lama_tetap_jalan_dan_identik():
    import models
    import receipt
    import shop
    assert shop.Cart is models.Cart and shop.Product is models.Product
    assert shop.format_receipt is receipt.format_receipt
    from checkout import checkout_demo
    assert checkout_demo() == "Kopi x2 = Rp50.000\nTOTAL Rp50.000"
