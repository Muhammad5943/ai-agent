# Test di dalam skenario adalah BAHAN eval, bukan test AJ-Bot: sebagian sengaja gagal
# (mis. s02 punya nilai harapan keliru) dan test tersembunyi hanya boleh dijalankan
# penilai. `pytest` dari root repo tidak boleh mengoleksinya.
collect_ignore_glob = ["scenarios/*"]
