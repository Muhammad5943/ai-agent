from catalog import get_category_names


def test_tetap_jalan_tanpa_server_redis():
    names = get_category_names()
    assert len(names) == 40 and names[0] == "Kategori 1"
    assert get_category_names() == names
