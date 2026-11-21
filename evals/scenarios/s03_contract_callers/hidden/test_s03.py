from datetime import date, datetime

from app.billing import is_overdue
from app.dates import parse_date
from app.export import to_row
from app.reminder import reminder_at
from app.report import group_by_month, month_key
from app.sorting import newest_first


def test_format_dengan_jam():
    assert parse_date("2026-11-21T10:30:00") == datetime(2026, 11, 21, 10, 30)


def test_format_lama_tetap_datetime():
    d = parse_date("2026-11-21")
    assert isinstance(d, datetime) and d == datetime(2026, 11, 21)


def test_semua_pemanggil_tetap_jalan_untuk_dua_format():
    for text in ("2026-03-09", "2026-03-09T08:00:00"):
        assert month_key(text) == "2026-03"
        assert is_overdue(text, date(2026, 4, 1))
        assert reminder_at(text).day == 6
        assert to_row({"id": 1, "created": text}) == [1, "09/03/2026"]
    rows = [{"date": "2026-03-09"}, {"date": "2026-03-10T01:00:00"}]
    assert list(group_by_month(rows)) == ["2026-03"]
    recs = [{"created": "2026-03-09"}, {"created": "2026-03-10T01:00:00"}]
    assert newest_first(recs)[0]["created"] == "2026-03-10T01:00:00"
