"""Perhitungan cicilan kredit (anuitas)."""


def monthly_payment(principal, annual_rate, months):
    """
    Cicilan bulanan tetap (metode anuitas).

    principal   : pokok pinjaman (Rp)
    annual_rate : bunga per tahun sebagai pecahan, mis. 0.12 untuk 12%
    months      : tenor dalam bulan
    """
    if months <= 0:
        raise ValueError("tenor harus > 0")
    r = annual_rate / 12 / 100
    if r == 0:
        return round(principal / months, 2)
    return round(principal * r / (1 - (1 + r) ** -months), 2)
