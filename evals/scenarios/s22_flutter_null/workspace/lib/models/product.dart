class Product {
  final String code;
  final String name;
  final int price;

  const Product({required this.code, required this.name, required this.price});

  factory Product.fromMap(Map<String, Object> map) => Product(
        code: map['code'] as String,
        name: map['name'] as String,
        price: map['price'] as int,
      );
}
