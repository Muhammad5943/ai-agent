from datetime import timedelta

from app.dates import parse_date


def reminder_at(due_text, days_before=3):
    return parse_date(due_text) - timedelta(days=days_before)
