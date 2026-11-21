"""Utilitas waktu untuk modul konfigurasi."""


def format_seconds(total):
    """5400 -> '1h30m'."""
    h, rest = divmod(int(total), 3600)
    m, s = divmod(rest, 60)
    parts = [f"{v}{u}" for v, u in ((h, "h"), (m, "m"), (s, "s")) if v]
    return "".join(parts) or "0s"


import re as _re

_DURATION = _re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")


def parse_duration(text):
    """'1h30m' -> 5400. ValueError untuk string kosong atau format tak dikenal."""
    m = _DURATION.fullmatch(text.strip()) if isinstance(text, str) else None
    if not m or not any(m.groups()):
        raise ValueError(f"durasi tidak valid: {text!r}")
    h, mi, s = (int(g or 0) for g in m.groups())
    return h * 3600 + mi * 60 + s
