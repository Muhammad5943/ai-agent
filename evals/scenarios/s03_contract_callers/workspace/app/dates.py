from datetime import datetime


def parse_date(text):
    """Mengubah string tanggal 'YYYY-MM-DD' dari API menjadi datetime."""
    return datetime.strptime(text.strip(), "%Y-%m-%d")
