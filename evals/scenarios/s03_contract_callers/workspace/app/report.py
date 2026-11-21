from app.dates import parse_date


def month_key(text):
    d = parse_date(text)
    return f"{d.year}-{d.month:02d}"


def group_by_month(rows):
    out = {}
    for row in rows:
        out.setdefault(month_key(row["date"]), []).append(row)
    return out
