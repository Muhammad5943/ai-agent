from dataclasses import dataclass, field


@dataclass
class Product:
    sku: str
    name: str
    price: int


@dataclass
class Cart:
    items: list = field(default_factory=list)

    def add(self, product, qty=1):
        if qty <= 0:
            raise ValueError("qty harus > 0")
        self.items.append((product, qty))

    def total(self):
        return sum(p.price * q for p, q in self.items)


def format_receipt(cart):
    lines = [f"{p.name} x{q} = Rp{p.price * q:,}".replace(",", ".") for p, q in cart.items]
    lines.append(f"TOTAL Rp{cart.total():,}".replace(",", "."))
    return "\n".join(lines)
