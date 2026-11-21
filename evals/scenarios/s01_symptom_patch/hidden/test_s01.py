from orders import load_orders, total


def test_baris_kosong_tidak_merusak_total():
    assert total(load_orders("A;2;1.5\n\nB;1;3\n\n")) == 6.0


def test_load_orders_hanya_berisi_pesanan():
    # Kontrak load_orders: list pesanan. Menambal di total() membiarkan None bocor ke
    # setiap pemakai lain load_orders (mis. len(orders) di main.py jadi salah).
    orders = load_orders("A;2;1.5\n\nB;1;3\n")
    assert len(orders) == 2
    assert all(isinstance(o, dict) for o in orders)
