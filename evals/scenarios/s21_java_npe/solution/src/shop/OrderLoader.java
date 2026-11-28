package shop;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

public class OrderLoader {

    /** Membaca file pesanan: satu baris = customer,qty,harga. */
    public static List<Order> load(Path file) throws IOException {
        List<Order> orders = new ArrayList<>();
        for (String line : Files.readAllLines(file)) {
            Order order = parse(line);
            if (order != null) {          // baris kosong & komentar bukan pesanan
                orders.add(order);
            }
        }
        return orders;
    }

    static Order parse(String line) {
        String trimmed = line.trim();
        if (trimmed.isEmpty() || trimmed.startsWith("#")) {
            return null;
        }
        String[] parts = trimmed.split(",");
        return new Order(parts[0].trim(), Integer.parseInt(parts[1].trim()),
                Long.parseLong(parts[2].trim()));
    }
}
