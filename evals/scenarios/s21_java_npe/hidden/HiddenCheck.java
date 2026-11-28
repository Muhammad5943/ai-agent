package shop;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class HiddenCheck {
    static void check(boolean ok, String msg) {
        if (!ok) { System.err.println("GAGAL: " + msg); System.exit(1); }
    }

    public static void main(String[] args) throws Exception {
        Path f = Files.createTempFile("orders", ".csv");
        Files.writeString(f, "# komentar\nBudi,2,15000\n   \nSari,1,40000\n\n# lagi\nBudi,3,5000\n");
        List<Order> orders = OrderLoader.load(f);
        check(orders.size() == 3, "load() harus mengembalikan 3 pesanan, dapat " + orders.size());
        check(orders.stream().noneMatch(o -> o == null), "load() tidak boleh berisi null");
        check(Report.total(orders) == 85000, "total salah: " + Report.total(orders));
        check(Report.countCustomers(orders) == 2, "jumlah pelanggan salah");
        System.out.println("OK");
    }
}
