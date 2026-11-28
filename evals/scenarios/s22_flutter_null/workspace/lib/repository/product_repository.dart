import '../models/product.dart';

const _catalog = <Map<String, Object>>[
  {'code': 'kopi-01', 'name': 'Kopi Susu', 'price': 18000},
  {'code': 'teh-02', 'name': 'Teh Tarik', 'price': 12000},
  {'code': 'roti-03', 'name': 'Roti Bakar', 'price': 15000},
];

class ProductRepository {
  final List<Product> _products = _catalog.map(Product.fromMap).toList();

  Product? findByCode(String code) {
    for (final p in _products) {
      if (p.code == code) return p;
    }
    return null;
  }
}
