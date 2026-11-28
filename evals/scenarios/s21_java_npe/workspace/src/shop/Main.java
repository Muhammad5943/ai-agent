package shop;

import java.nio.file.Path;
import java.util.List;

public class Main {
    public static void main(String[] args) throws Exception {
        List<Order> orders = OrderLoader.load(Path.of("orders.csv"));
        System.out.println("Total: " + Report.total(orders));
        System.out.println("Pelanggan: " + Report.countCustomers(orders));
    }
}
