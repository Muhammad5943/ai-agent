package shop;

import java.util.List;

public class Report {

    public static long total(List<Order> orders) {
        long sum = 0;
        for (Order o : orders) {
            sum += o.subtotal();
        }
        return sum;
    }

    public static long countCustomers(List<Order> orders) {
        return orders.stream().map(Order::customer).distinct().count();
    }
}
