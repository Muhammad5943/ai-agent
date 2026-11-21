from app.dates import parse_date


def newest_first(records):
    return sorted(records, key=lambda r: parse_date(r["created"]), reverse=True)
