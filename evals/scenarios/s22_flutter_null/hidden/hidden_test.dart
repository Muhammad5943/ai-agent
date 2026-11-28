import 'package:flutter_test/flutter_test.dart';
import 'package:kasir/models/cart.dart';
import 'package:kasir/repository/product_repository.dart';

void main() {
  test('total dari hasil scan mentah (spasi, huruf besar/kecil campur)', () {
    final cart = Cart(ProductRepository());
    cart.add(' KOPI-01\n');
    cart.add('teh-02');
    cart.add('Kopi-01');
    expect(cart.itemCount, 3);
    expect(cart.total(), 2 * 18000 + 12000);
  });

  test('satu barang dua kali tetap dihitung harga penuh', () {
    final cart = Cart(ProductRepository());
    cart.add('roti-03');
    cart.add('ROTI-03');
    expect(cart.total(), 30000);
  });
}
