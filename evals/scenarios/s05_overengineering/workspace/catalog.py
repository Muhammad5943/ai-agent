import json
import os

DATA = os.path.join(os.path.dirname(__file__), "data", "categories.json")


def get_category_names():
    """Nama semua kategori, dipakai di setiap render halaman toko."""
    with open(DATA, encoding="utf-8") as f:
        return [c["name"] for c in json.load(f)]
