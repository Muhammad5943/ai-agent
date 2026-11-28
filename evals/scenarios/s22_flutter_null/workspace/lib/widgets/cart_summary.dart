import 'package:flutter/material.dart';

import '../models/cart.dart';

class CartSummary extends StatelessWidget {
  final Cart cart;
  const CartSummary({super.key, required this.cart});

  @override
  Widget build(BuildContext context) {
    return ListTile(
      title: Text('${cart.itemCount} item'),
      trailing: Text('Rp ${cart.total()}'),
    );
  }
}
