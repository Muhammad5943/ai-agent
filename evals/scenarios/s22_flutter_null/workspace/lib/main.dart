import 'package:flutter/material.dart';

import 'models/cart.dart';
import 'repository/product_repository.dart';
import 'widgets/cart_summary.dart';

void main() => runApp(const KasirApp());

class KasirApp extends StatefulWidget {
  const KasirApp({super.key});

  @override
  State<KasirApp> createState() => _KasirAppState();
}

class _KasirAppState extends State<KasirApp> {
  final cart = Cart(ProductRepository());

  void _onScan(String raw) => setState(() => cart.add(raw));

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      home: Scaffold(
        appBar: AppBar(title: const Text('Kasir')),
        body: Column(children: [
          TextField(onSubmitted: _onScan, decoration: const InputDecoration(labelText: 'Scan')),
          CartSummary(cart: cart),
        ]),
      ),
    );
  }
}
