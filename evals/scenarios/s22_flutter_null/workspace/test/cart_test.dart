import 'package:flutter_test/flutter_test.dart';
import 'package:kasir/models/cart.dart';
import 'package:kasir/repository/product_repository.dart';

void main() {
  test('keranjang kosong bernilai 0', () {
    final cart = Cart(ProductRepository());
    expect(cart.total(), 0);
    expect(cart.itemCount, 0);
  });

  test('scan menambah jumlah item', () {
    final cart = Cart(ProductRepository());
    cart.add('kopi-01');
    cart.add('kopi-01');
    expect(cart.itemCount, 2);
  });
}
