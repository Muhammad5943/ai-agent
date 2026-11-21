from datetime import datetime


def parse_date(text):
    """Mengubah string 'YYYY-MM-DD' atau ISO 'YYYY-MM-DDTHH:MM:SS' menjadi datetime."""
    return datetime.fromisoformat(text.strip())
