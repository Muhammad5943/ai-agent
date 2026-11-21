from orders import load_orders, total

with open("orders.txt", encoding="utf-8") as f:
    orders = load_orders(f.read())

print(f"Jumlah pesanan: {len(orders)}")
print(f"Total: {total(orders):.2f}")
