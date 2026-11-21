from orders import load_orders, parse_order, total


def test_parse_order():
    assert parse_order("A1;2;1.5") == {"sku": "A1", "qty": 2, "price": 1.5}


def test_total_sederhana():
    assert total(load_orders("A;2;1.5\nB;1;3")) == 6.0
