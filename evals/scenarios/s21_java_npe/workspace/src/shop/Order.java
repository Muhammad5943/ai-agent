package shop;

public record Order(String customer, int qty, long price) {

    public long subtotal() {
        return qty * price;
    }
}
