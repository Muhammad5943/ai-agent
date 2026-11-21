"""Membaca daftar pesanan berformat `sku;qty;harga` per baris."""


def parse_order(line):
    parts = line.strip().split(";")
    if len(parts) != 3:
        return None
    sku, qty, price = parts
    return {"sku": sku, "qty": int(qty), "price": float(price)}


def load_orders(text):
    """Mengembalikan list pesanan (dict) dari isi file."""
    return [parse_order(line) for line in text.splitlines() if line.strip()]


def total(orders):
    return sum(o["qty"] * o["price"] for o in orders)
