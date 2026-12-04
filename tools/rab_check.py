"""
Pemeriksa RAB (.xlsx) untuk `code_check` — revisi #10 (xplan/revision-aj-bot-10-rab.md).

Kenapa ada: RAB yang ditulis agent sebelumnya tidak diperiksa sama sekali (`code_check`
melewati .xlsx), sehingga "RAB sudah dicek" tidak berarti apa-apa. Kesalahan RAB yang
paling mahal justru mekanis: jumlah ≠ volume × harga, rentang SUM yang melewatkan baris,
total yang menjumlah item DAN subtotal. Semuanya bisa dibuktikan dari isi file.

Kontrak sama dengan lapisan deteksi bug lainnya: `[BUG]` hanya untuk yang terbukti dari
angka/rumus; yang lain jadi catatan. Rumus yang tidak bisa dievaluasi menghasilkan nilai
"tidak diketahui" dan TIDAK PERNAH menjadi dasar tuduhan.

openpyxl tidak menghitung rumus, dan file yang ditulis openpyxl tidak punya nilai cache,
jadi rumus dievaluasi sendiri di sini (subset fungsi yang dipakai RAB). LibreOffice tidak
diandalkan karena belum tentu terpasang.
"""

from __future__ import annotations

import math
import re

from tools.syntax_check import CERTAIN_MARK

RAB_EXT = frozenset({".xlsx", ".xlsm"})

MAX_ROWS = 3000          # per sheet; RAB besar tetap muat, file data mentah raksasa tidak
MAX_DEPTH = 300          # rantai rumus (subtotal berjalan) sebelum dianggap tidak diketahui


class _Unknown:
    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN = _Unknown()


class XlError:
    def __init__(self, code: str):
        self.code = code

    def __repr__(self) -> str:
        return self.code


# ---------------------------------------------------------------------------- tokenizer

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<err>\#(?:REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!))
  | (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)
  | (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
  | (?P<func>[A-Za-z_][\w.]*(?=\())
  | (?P<bool>TRUE|FALSE)\b
  | (?P<op><>|<=|>=|[-+*/^&=<>%(),;])
""", re.X | re.I)


def _tokenize(text: str) -> list[tuple[str, str]] | None:
    pos, out = 0, []
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            return None                      # sintaks yang tidak dikenal → tidak diketahui
        kind = m.lastgroup
        if kind != "ws":
            out.append((kind, m.group()))
        pos = m.end()
    return out


def col_to_idx(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def idx_to_col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


_CELL = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")


def parse_ref(ref: str, default_sheet: str) -> tuple[str, int, int, int, int]:
    """'Sheet'!A1:B3 → (sheet, row1, col1, row2, col2) terurut."""
    sheet = default_sheet
    if "!" in ref:
        sheet, ref = ref.rsplit("!", 1)
        if sheet.startswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    parts = ref.split(":")
    m1 = _CELL.fullmatch(parts[0])
    m2 = _CELL.fullmatch(parts[-1])
    r1, c1 = int(m1.group(2)), col_to_idx(m1.group(1))
    r2, c2 = int(m2.group(2)), col_to_idx(m2.group(1))
    return sheet, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


# ---------------------------------------------------------------------------- evaluator

class Workbook:
    """Nilai sel dengan rumus dievaluasi sendiri; cache nilai Excel sebagai cadangan."""

    def __init__(self, path: str):
        import openpyxl
        self.wb = openpyxl.load_workbook(path, data_only=False)
        try:
            self.cached = openpyxl.load_workbook(path, data_only=True)
        except Exception:
            self.cached = None
        self._memo: dict[tuple[str, int, int], object] = {}
        self._active: set[tuple[str, int, int]] = set()
        self.sheet_names = self.wb.sheetnames

    def raw(self, sheet: str, row: int, col: int):
        if sheet not in self.wb.sheetnames:
            return XlError("#REF!")
        return self.wb[sheet].cell(row=row, column=col).value

    def formula(self, sheet: str, row: int, col: int) -> str | None:
        v = self.raw(sheet, row, col)
        if isinstance(v, str) and v.startswith("="):
            return v
        # openpyxl ≥3.1: rumus array/data table berupa objek; tidak dievaluasi.
        if v is not None and not isinstance(v, (str, int, float, bool)) and hasattr(v, "text"):
            return "=" + str(getattr(v, "text", ""))
        return None

    def value(self, sheet: str, row: int, col: int, depth: int = 0):
        key = (sheet, row, col)
        if key in self._memo:
            return self._memo[key]
        raw = self.raw(sheet, row, col)
        if isinstance(raw, XlError):
            return raw
        f = self.formula(sheet, row, col)
        if f is None:
            if isinstance(raw, str) and raw.strip().startswith("#") and raw.strip().upper() in (
                    "#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"):
                raw = XlError(raw.strip().upper())
            self._memo[key] = raw
            return raw
        if key in self._active or depth > MAX_DEPTH:
            return UNKNOWN                       # referensi melingkar / terlalu dalam
        self._active.add(key)
        try:
            result = _Evaluator(self, sheet, depth).run(f[1:])
        finally:
            self._active.discard(key)
        if result is UNKNOWN and self.cached is not None and sheet in self.cached.sheetnames:
            cv = self.cached[sheet].cell(row=row, column=col).value
            if isinstance(cv, (int, float)) and not isinstance(cv, bool):
                result = cv
        self._memo[key] = result
        return result


def _num(v):
    """Nilai skalar → angka untuk aritmetika (sel kosong = 0, teks = tidak diketahui)."""
    if v is None:
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, XlError) or v is UNKNOWN:
        return v
    if isinstance(v, str):
        if v.strip() == "":
            return 0
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return XlError("#VALUE!")
    return UNKNOWN


def _bad(*vals):
    for v in vals:
        if isinstance(v, XlError):
            return v
    for v in vals:
        if v is UNKNOWN:
            return UNKNOWN
    return None


class _Range:
    def __init__(self, values: list):
        self.values = values


class _Evaluator:
    def __init__(self, wb: Workbook, sheet: str, depth: int):
        self.wb, self.sheet, self.depth = wb, sheet, depth
        self.toks: list[tuple[str, str]] = []
        self.i = 0

    def run(self, text: str):
        toks = _tokenize(text)
        if toks is None:
            return UNKNOWN
        self.toks, self.i = toks, 0
        try:
            v = self.compare()
            if self.i != len(self.toks):
                return UNKNOWN
        except (_Unsupported, IndexError, ValueError, OverflowError, TypeError):
            return UNKNOWN
        if isinstance(v, _Range):
            return UNKNOWN
        return v

    # -- helpers
    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def scalar(self, v):
        if isinstance(v, _Range):
            return v.values[0] if len(v.values) == 1 else UNKNOWN
        return v

    # -- grammar (presedensi Excel)
    def compare(self):
        left = self.concat()
        while self.peek()[0] == "op" and self.peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            right = self.concat()
            a, b = self.scalar(left), self.scalar(right)
            bad = _bad(a, b)
            if bad is not None:
                left = bad
                continue
            if isinstance(a, str) or isinstance(b, str):
                a, b = str(a or "").lower(), str(b or "").lower()
            else:
                a, b = _num(a), _num(b)
            left = {"=": a == b, "<>": a != b, "<": a < b, ">": a > b,
                    "<=": a <= b, ">=": a >= b}[op]
        return left

    def concat(self):
        left = self.additive()
        while self.peek() == ("op", "&"):
            self.take()
            right = self.additive()
            a, b = self.scalar(left), self.scalar(right)
            bad = _bad(a, b)
            left = bad if bad is not None else f"{'' if a is None else a}{'' if b is None else b}"
        return left

    def additive(self):
        left = self.mult()
        while self.peek()[0] == "op" and self.peek()[1] in "+-":
            op = self.take()[1]
            right = self.mult()
            a, b = _num(self.scalar(left)), _num(self.scalar(right))
            bad = _bad(a, b)
            left = bad if bad is not None else (a + b if op == "+" else a - b)
        return left

    def mult(self):
        left = self.power()
        while self.peek()[0] == "op" and self.peek()[1] in "*/":
            op = self.take()[1]
            right = self.power()
            a, b = _num(self.scalar(left)), _num(self.scalar(right))
            bad = _bad(a, b)
            if bad is not None:
                left = bad
            elif op == "*":
                left = a * b
            else:
                left = XlError("#DIV/0!") if b == 0 else a / b
        return left

    def power(self):
        left = self.unary()
        while self.peek() == ("op", "^"):
            self.take()
            right = self.unary()
            a, b = _num(self.scalar(left)), _num(self.scalar(right))
            bad = _bad(a, b)
            left = bad if bad is not None else a ** b
        return left

    def unary(self):
        if self.peek()[0] == "op" and self.peek()[1] in "+-":
            op = self.take()[1]
            v = _num(self.scalar(self.unary()))
            bad = _bad(v)
            return bad if bad is not None else (-v if op == "-" else v)
        return self.percent()

    def percent(self):
        v = self.primary()
        while self.peek() == ("op", "%"):
            self.take()
            n = _num(self.scalar(v))
            v = _bad(n) if _bad(n) is not None else n / 100
        return v

    def primary(self):
        kind, text = self.take()
        if kind == "num":
            return float(text) if any(c in text for c in ".eE") else int(text)
        if kind == "str":
            return text[1:-1].replace('""', '"')
        if kind == "bool":
            return text.upper() == "TRUE"
        if kind == "err":
            return XlError(text.upper())
        if kind == "ref":
            sheet, r1, c1, r2, c2 = parse_ref(text, self.sheet)
            if sheet not in self.wb.sheet_names:
                return XlError("#REF!")
            if (r2 - r1 + 1) * (c2 - c1 + 1) > 20000:
                raise _Unsupported()
            vals = [self.wb.value(sheet, r, c, self.depth + 1)
                    for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
            if r1 == r2 and c1 == c2:
                return vals[0]
            return _Range(vals)
        if kind == "func":
            return self.call(text.upper())
        if kind == "op" and text == "(":
            v = self.compare()
            if self.take() != ("op", ")"):
                raise _Unsupported()
            return v
        raise _Unsupported()

    def call(self, name: str):
        if self.take() != ("op", "("):
            raise _Unsupported()
        args = []
        if self.peek() != ("op", ")"):
            while True:
                args.append(self.compare())
                if self.peek()[0] == "op" and self.peek()[1] in ",;":
                    self.take()
                    continue
                break
        if self.take() != ("op", ")"):
            raise _Unsupported()
        name = name.removeprefix("_XLFN.")
        fn = _FUNCS.get(name)
        if fn is None:
            raise _Unsupported()
        return fn(self, args)


class _Unsupported(Exception):
    pass


def _flat_numbers(args) -> list | XlError | _Unknown:
    """Argumen agregat: rentang mengabaikan teks/kosong (seperti Excel), skalar dipaksa angka."""
    out = []
    for a in args:
        vals = a.values if isinstance(a, _Range) else [a]
        for v in vals:
            if isinstance(v, XlError) or v is UNKNOWN:
                return v
            if isinstance(a, _Range):
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(v)
            else:
                n = _num(v)
                if _bad(n) is not None:
                    return n
                out.append(n)
    return out


def _agg(fn):
    def run(ev, args):
        nums = _flat_numbers(args)
        if not isinstance(nums, list):
            return nums
        return fn(nums)
    return run


def _round_fn(mode):
    def run(ev, args):
        if not args:
            raise _Unsupported()
        x = _num(ev.scalar(args[0]))
        d = _num(ev.scalar(args[1])) if len(args) > 1 else 0
        bad = _bad(x, d)
        if bad is not None:
            return bad
        d = int(d)
        f = 10 ** d
        if mode == "round":
            # Excel membulatkan setengah menjauhi nol, bukan banker's rounding Python.
            return math.copysign(math.floor(abs(x) * f + 0.5 + 1e-9), x) / f
        if mode == "up":
            return math.copysign(math.ceil(abs(x) * f - 1e-9), x) / f
        return math.copysign(math.floor(abs(x) * f + 1e-9), x) / f
    return run


def _multiple(mode):
    def run(ev, args):
        x = _num(ev.scalar(args[0]))
        m = _num(ev.scalar(args[1])) if len(args) > 1 else 1
        bad = _bad(x, m)
        if bad is not None:
            return bad
        if m == 0:
            return 0
        return (math.ceil(x / m - 1e-12) if mode == "ceil" else math.floor(x / m + 1e-12)) * m
    return run


def _sumproduct(ev, args):
    arrays = []
    for a in args:
        vals = a.values if isinstance(a, _Range) else [a]
        arrays.append(vals)
    if not arrays or len({len(x) for x in arrays}) != 1:
        return XlError("#VALUE!")
    total = 0
    for row in zip(*arrays):
        p = 1
        for v in row:
            bad = _bad(v)
            if bad is not None:
                return bad
            p *= v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
        total += p
    return total


def _if(ev, args):
    if not args:
        raise _Unsupported()
    cond = ev.scalar(args[0])
    bad = _bad(cond)
    if bad is not None:
        return bad
    truthy = bool(cond) if not isinstance(cond, str) else cond != ""
    if truthy:
        return ev.scalar(args[1]) if len(args) > 1 else True
    return ev.scalar(args[2]) if len(args) > 2 else False


_FUNCS = {
    "SUM": _agg(sum),
    "PRODUCT": _agg(lambda xs: math.prod(xs) if xs else 0),
    "MIN": _agg(lambda xs: min(xs) if xs else 0),
    "MAX": _agg(lambda xs: max(xs) if xs else 0),
    "AVERAGE": _agg(lambda xs: sum(xs) / len(xs) if xs else XlError("#DIV/0!")),
    "COUNT": _agg(len),
    "ABS": lambda ev, a: _num(ev.scalar(a[0])) if _bad(_num(ev.scalar(a[0]))) else abs(_num(ev.scalar(a[0]))),
    "ROUND": _round_fn("round"),
    "ROUNDUP": _round_fn("up"),
    "ROUNDDOWN": _round_fn("down"),
    "CEILING": _multiple("ceil"),
    "CEILING.MATH": _multiple("ceil"),
    "FLOOR": _multiple("floor"),
    "FLOOR.MATH": _multiple("floor"),
    "SUMPRODUCT": _sumproduct,
    "IF": _if,
}


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ---------------------------------------------------------------------------- tabel RAB

_H_JUMLAH = re.compile(r"^\s*(jumlah|total|amount|biaya)\b|jumlah\s+harga|total\s+harga", re.I)
_H_HARGA = re.compile(r"harga\s*sat|^\s*harga\b|unit\s*(price|rate)|^\s*h\.?\s*sat", re.I)
_H_VOL = re.compile(r"^\s*vol(ume)?\b\.?|kuantitas|\bqty\b|quantity|banyak(nya)?|koef", re.I)
_H_SAT = re.compile(r"^\s*sat(uan)?\.?\s*$|^\s*unit\s*$", re.I)
_H_URAIAN = re.compile(r"uraian|pekerjaan|deskripsi|description|\bitem\b|nama|komponen", re.I)

_TOTAL_LABEL = re.compile(r"\b(jumlah|sub\s*-?\s*total|total|rekap|grand|dibulatkan|ppn|pajak|"
                          r"overhead|keuntungan|profit|biaya\s+umum)\b", re.I)


class Table:
    def __init__(self, sheet: str, header_row: int, cols: dict[str, int]):
        self.sheet = sheet
        self.header_row = header_row
        self.cols = cols                      # 'vol','harga','jumlah','sat'?,'uraian'?
        self.items: list[int] = []
        self.sum_rows: dict[int, set[int]] = {}   # baris → baris kolom jumlah yang dijumlah
        self.end_row = header_row


def _header_text(ws, row: int, col: int) -> str:
    v = ws.cell(row=row, column=col).value
    return str(v).strip() if isinstance(v, str) else ""


def _classify_header(texts: dict[int, str]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for col, t in texts.items():
        if not t:
            continue
        # urutan penting: "Jumlah Harga" adalah jumlah, bukan harga satuan.
        if _H_JUMLAH.search(t):
            found.setdefault("jumlah", []).append(col)
        elif _H_HARGA.search(t):
            found.setdefault("harga", []).append(col)
        elif _H_VOL.search(t):
            found.setdefault("vol", []).append(col)
        elif _H_SAT.search(t):
            found.setdefault("sat", []).append(col)
        elif _H_URAIAN.search(t):
            found.setdefault("uraian", []).append(col)
    return found


def find_tables(wb: Workbook) -> tuple[list[Table], list[str]]:
    tables: list[Table] = []
    notes: list[str] = []
    for sheet in wb.sheet_names:
        ws = wb.wb[sheet]
        max_row = min(ws.max_row or 0, MAX_ROWS)
        max_col = min(ws.max_column or 0, 40)
        row = 1
        sheet_tables: list[Table] = []
        while row <= max_row:
            texts = {c: _header_text(ws, row, c) for c in range(1, max_col + 1)}
            if sum(1 for t in texts.values() if t) < 3:
                row += 1
                continue
            found = _classify_header(texts)
            # Header dua baris ("Harga" / "Satuan (Rp)"): gabungkan dengan baris di bawahnya.
            if not all(k in found for k in ("vol", "harga", "jumlah")) and row < max_row:
                below = {c: _header_text(ws, row + 1, c) for c in range(1, max_col + 1)}
                merged = {c: f"{texts[c]} {below[c]}".strip() for c in texts}
                found2 = _classify_header(merged)
                if all(k in found2 for k in ("vol", "harga", "jumlah")):
                    found, row = found2, row + 1
            if all(k in found for k in ("vol", "harga", "jumlah")):
                if any(len(found[k]) > 1 for k in ("vol", "harga", "jumlah")):
                    notes.append(
                        f"{sheet}!{row}: tabel dengan beberapa kolom harga/jumlah (mis. bahan & "
                        "upah terpisah) — aritmetika per baris tidak diperiksa")
                    row += 1
                    continue
                cols = {k: v[0] for k, v in found.items() if len(v) == 1}
                t = Table(sheet, row, cols)
                if sheet_tables:
                    sheet_tables[-1].end_row = row - 1
                sheet_tables.append(t)
            row += 1
        if sheet_tables:
            sheet_tables[-1].end_row = max_row
        tables.extend(sheet_tables)
    return tables, notes


_SUM_ARGS = re.compile(r"^=\s*SUM\s*\((.*)\)\s*$", re.I)


def _sum_covered_rows(formula: str, sheet: str, col: int) -> set[int] | None:
    """Baris di kolom `col` yang dijumlah oleh `=SUM(...)` murni. None = bukan bentuk itu."""
    m = _SUM_ARGS.match(formula or "")
    if not m:
        return None
    rows: set[int] = set()
    for arg in re.split(r"[,;]", m.group(1)):
        arg = arg.strip()
        if not arg:
            continue
        if not re.fullmatch(r"(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?\$?[A-Za-z]{1,3}\$?\d+"
                            r"(?::\$?[A-Za-z]{1,3}\$?\d+)?", arg):
            return None
        s, r1, c1, r2, c2 = parse_ref(arg, sheet)
        if s != sheet or c1 != col or c2 != col:
            return None
        rows.update(range(r1, r2 + 1))
    return rows or None


def _fmt(x) -> str:
    if not is_number(x):
        return str(x)
    if abs(x - round(x)) < 1e-6:
        return f"{int(round(x)):,}".replace(",", ".")
    return f"{x:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


_UNIT_RULES = (
    (re.compile(r"\b(pembesian|besi\s+tulangan|tulangan\s+besi|baja\s+tulangan)\b", re.I),
     ("kg", "ton", "kilogram"), "pembesian biasanya dalam kg"),
    (re.compile(r"\b(plester(an)?|acian|pengecatan|cat\s+(dinding|tembok|plafon)|pasang(an)?\s+keramik|"
                r"pasang(an)?\s+granit)\b", re.I), ("m2", "m²", "m^2"), "pekerjaan luasan biasanya dalam m²"),
    (re.compile(r"\b(galian|urugan|timbunan)\s+tanah\b", re.I), ("m3", "m³", "m^3"),
     "pekerjaan tanah biasanya dalam m³"),
)


def _unit_note(uraian: str, sat: str) -> str | None:
    if not uraian or not sat:
        return None
    s = sat.strip().lower().replace(" ", "")
    for rx, allowed, why in _UNIT_RULES:
        if rx.search(uraian):
            if s not in allowed and not any(s.startswith(a) for a in allowed):
                return why
            return None
    if re.search(r"\bbeton\b", uraian, re.I) and not re.search(
            r"bekisting|pembesian|tulangan|besi|precast|pracetak|pagar|kanstin|paving|buis|"
            r"\bbuah\b|\bunit\b|\bbh\b", uraian, re.I):
        if s in ("m2", "m²") and re.search(r"\b(cor|beton\s+k-?\d|beton\s+fc|beton\s+mutu)", uraian, re.I):
            return "volume beton cor biasanya dalam m³"
    return None


def rab_findings(path: str) -> tuple[list[str], list[str], list[str]]:
    """(bugs, notes, info) untuk satu file .xlsx. Tidak melempar exception."""
    try:
        wb = Workbook(path)
    except Exception as e:
        # Bisa jadi file Excel sah yang tidak terbaca openpyxl (stylesheet tak lazim, korpus
        # 4 Des 2026) — bukan bukti file rusak, jadi catatan, bukan [BUG].
        return [], [f"tidak bisa dibaca openpyxl ({type(e).__name__}: {str(e)[:120]}) — "
                    "hitungan TIDAK diperiksa"], []

    bugs: list[str] = []
    notes: list[str] = []
    info: list[str] = []

    # #REF! di rumus mana pun: referensi rusak, pasti salah.
    for sheet in wb.sheet_names:
        ws = wb.wb[sheet]
        for row in ws.iter_rows(max_row=min(ws.max_row or 0, MAX_ROWS)):
            for cell in row:
                v = cell.value
                if isinstance(v, str) and v.startswith("=") and "#REF!" in v.upper():
                    bugs.append(f"{CERTAIN_MARK} {sheet}!{cell.coordinate}: rumus berisi referensi "
                                f"rusak `{v[:80]}` (#REF!)")

    tables, tnotes = find_tables(wb)
    notes.extend(tnotes)
    if not tables:
        info.append("Tidak ditemukan tabel RAB/AHSP (header Volume/Koefisien + Harga Satuan + "
                    "Jumlah); hanya rumus rusak yang diperiksa.")
        return bugs[:20], notes, info

    for t in tables:
        _check_table(wb, t, bugs, notes, info)

    return bugs[:25], notes[:25], info[:20]


def _check_table(wb: Workbook, t: Table, bugs: list, notes: list, info: list) -> None:
    sh = t.sheet
    vc, hc, jc = t.cols["vol"], t.cols["harga"], t.cols["jumlah"]
    sc, uc = t.cols.get("sat"), t.cols.get("uraian")
    jl = idx_to_col(jc)

    items: list[int] = []
    sum_rows: dict[int, set[int]] = {}
    hard_items: list[int] = []
    formula_items = 0
    empty_streak = 0

    for r in range(t.header_row + 1, t.end_row + 1):
        jf = wb.formula(sh, r, jc)
        if jf:
            covered = _sum_covered_rows(jf, sh, jc)
            if covered is not None:
                sum_rows[r] = covered
        vol = wb.value(sh, r, vc)
        harga = wb.value(sh, r, hc)
        jumlah = wb.value(sh, r, jc)
        if all(wb.raw(sh, r, c) in (None, "") for c in (vc, hc, jc)):
            empty_streak += 1
            if empty_streak > 30:            # tabel sudah habis
                break
            continue
        empty_streak = 0
        if r in sum_rows or not is_number(vol) or vol == 0:
            continue
        label = str(wb.value(sh, r, uc) or "") if uc else ""
        if _TOTAL_LABEL.search(label) and not is_number(wb.raw(sh, r, hc)) and wb.formula(sh, r, hc) is None:
            continue
        items.append(r)
        sat = str(wb.value(sh, r, sc) or "") if sc else ""
        why = _unit_note(label, sat)
        if why:
            notes.append(f"{sh}!{r}: \"{label[:50]}\" bersatuan '{sat}' — {why}; periksa lagi")
        if jf is None:
            if is_number(wb.raw(sh, r, jc)):
                hard_items.append(r)
        else:
            formula_items += 1

        if isinstance(harga, XlError) or isinstance(jumlah, XlError):
            err = harga if isinstance(harga, XlError) else jumlah
            bugs.append(f"{CERTAIN_MARK} {sh}!{jl}{r}: hasil rumus {err.code}")
            continue
        if harga is None or (is_number(harga) and harga == 0):
            notes.append(f"{sh}!{r}: \"{label[:50]}\" punya volume tapi harga satuan kosong/0")
            continue
        if not (is_number(harga) and is_number(jumlah)):
            continue
        expected = vol * harga
        # Toleransi: 1% + pembulatan yang TERLIHAT (fungsi ROUND* di rumus, atau angka mati
        # yang bulat ke ratusan/ribuan). Toleransi absolut Rp1.000 untuk semua baris dulu
        # meloloskan salah rujuk di baris AHSP bernilai kecil (Mandor 0,01 OH: 1.800 vs 2.100).
        tol = max(abs(expected) * 0.01, 1.0)
        if jf and re.search(r"\b(ROUND\w*|CEILING|FLOOR|MROUND)\s*\(", jf, re.I):
            tol = max(tol, 1000)
        elif jf is None:
            for unit in (1000, 100, 10):
                if abs(jumlah) >= unit and abs(jumlah) % unit < 1e-6:
                    tol = max(tol, unit)
                    break
        if abs(jumlah - expected) > tol:
            src = f"rumus `{jf}`" if jf else "angka mati"
            bugs.append(
                f"{CERTAIN_MARK} {sh}!{jl}{r}: jumlah {_fmt(jumlah)} ≠ volume {_fmt(vol)} × harga "
                f"{_fmt(harga)} = {_fmt(expected)} ({src})"
                + (f" — \"{label[:40]}\"" if label else ""))

    item_set = set(items)
    # SUM yang melewatkan baris / menghitung dua kali.
    ordered = sorted(sum_rows)
    for idx, r in enumerate(ordered):
        covered = sum_rows[r]
        cov_items = covered & item_set
        cov_sums = {s for s in covered if s in sum_rows}
        for s in sorted(cov_sums):
            dup = sorted(sum_rows[s] & cov_items)
            if dup:
                bugs.append(
                    f"{CERTAIN_MARK} {sh}!{jl}{r}: `{wb.formula(sh, r, jc)}` menjumlah baris "
                    f"{', '.join(map(str, dup[:6]))} DAN subtotal {jl}{s} yang sudah memuatnya — "
                    "nilainya terhitung dua kali")
                break
        if cov_sums or not cov_items or max(covered) >= r:
            continue
        prev = max([p for p in ordered[:idx]] + [t.header_row])
        missed = [i for i in items if prev < i < r and i not in covered
                  and is_number(wb.value(sh, i, jc)) and wb.value(sh, i, jc) != 0]
        if missed:
            bugs.append(
                f"{CERTAIN_MARK} {sh}!{jl}{r}: `{wb.formula(sh, r, jc)}` tidak memuat baris item "
                f"{', '.join(map(str, missed[:6]))} di blok yang sama — subtotal kurang "
                f"{_fmt(sum(wb.value(sh, i, jc) for i in missed))}")

    if hard_items and formula_items:
        notes.append(
            f"{sh}: kolom jumlah berisi angka mati di baris {', '.join(map(str, hard_items[:8]))} "
            "sementara baris lain berumus — nilainya tidak ikut berubah bila volume/harga diubah")
    elif hard_items and len(hard_items) == len(items) and len(items) >= 3:
        notes.append(f"{sh}: semua jumlah ({len(items)} baris) berupa angka mati, bukan rumus "
                     "volume×harga — user tidak bisa mengubah harga tanpa menghitung ulang manual")

    # Ringkasan nilai (dihitung ulang dari rumus) — agar jawaban akhir mengutip angka file.
    summary = []
    for r in range(t.header_row + 1, t.end_row + 1):
        if r in item_set:
            continue
        label = ""
        for c in sorted({uc, *(range(1, jc))} - {None}):
            v = wb.raw(sh, r, c)
            if isinstance(v, str) and _TOTAL_LABEL.search(v):
                label = v.strip()
                break
        if not label:
            continue
        val = wb.value(sh, r, jc)
        if is_number(val):
            summary.append(f"{label[:40]} = {_fmt(val)}")
    head = f"{sh} (header baris {t.header_row}): {len(items)} item"
    if summary:
        head += "; " + "; ".join(summary[-8:])
    info.append(head)
