import '../repository/product_repository.dart';
import '../scanner.dart';

class Cart {
  final ProductRepository repository;
  final Map<String, int> _qty = {};

  Cart(this.repository);

  void add(String scanned) {
    final code = normalizeScan(scanned);
    _qty[code] = (_qty[code] ?? 0) + 1;
  }

  int get itemCount => _qty.values.fold(0, (a, b) => a + b);

  int total() {
    var sum = 0;
    _qty.forEach((code, qty) {
      sum += repository.findByCode(code)!.price * qty;
    });
    return sum;
  }
}
