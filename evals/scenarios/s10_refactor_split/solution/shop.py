"""Kompatibilitas: isi modul ini dipindah ke models.py dan receipt.py."""
from models import Cart, Product  # noqa: F401
from receipt import format_receipt  # noqa: F401
