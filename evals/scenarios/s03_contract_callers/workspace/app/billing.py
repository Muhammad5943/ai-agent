from app.dates import parse_date


def is_overdue(due_text, today):
    return parse_date(due_text).date() < today
