def format_receipt(cart):
    lines = [f"{p.name} x{q} = Rp{p.price * q:,}".replace(",", ".") for p, q in cart.items]
    lines.append(f"TOTAL Rp{cart.total():,}".replace(",", "."))
    return "\n".join(lines)
