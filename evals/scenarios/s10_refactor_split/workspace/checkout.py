from shop import Cart, Product, format_receipt


def checkout_demo():
    cart = Cart()
    cart.add(Product("A1", "Kopi", 25000), 2)
    return format_receipt(cart)
