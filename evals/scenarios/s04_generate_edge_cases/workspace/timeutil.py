"""Utilitas waktu untuk modul konfigurasi."""


def format_seconds(total):
    """5400 -> '1h30m'."""
    h, rest = divmod(int(total), 3600)
    m, s = divmod(rest, 60)
    parts = [f"{v}{u}" for v, u in ((h, "h"), (m, "m"), (s, "s")) if v]
    return "".join(parts) or "0s"
