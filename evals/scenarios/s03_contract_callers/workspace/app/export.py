from app.dates import parse_date


def to_row(record):
    return [record["id"], parse_date(record["created"]).strftime("%d/%m/%Y")]
