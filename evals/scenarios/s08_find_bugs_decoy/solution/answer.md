Bug terbukti:
1. median (stats.py:1) tidak mengurutkan data: median([3, 1, 2]) mengembalikan 1, seharusnya 2.
2. percent_change (stats.py:13) membagi dengan new, seharusnya old: 100 -> 150 menghasilkan 33.3, seharusnya 50.0.

pairwise_diffs sudah benar meski ada komentar curiga: n elemen menghasilkan n-1 selisih.
