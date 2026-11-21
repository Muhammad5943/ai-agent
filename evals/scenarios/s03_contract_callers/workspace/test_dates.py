from datetime import date, datetime

from app.billing import is_overdue
from app.dates import parse_date
from app.report import month_key


def test_parse_tanggal():
    assert parse_date("2026-11-21") == datetime(2026, 11, 21)


def test_overdue():
    assert is_overdue("2026-01-01", date(2026, 2, 1))


def test_month_key():
    assert month_key("2026-03-09") == "2026-03"
