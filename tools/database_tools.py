"""
Tools untuk analisis dan interaksi database (SQL & NoSQL).
Mendukung SQLite, PostgreSQL, MySQL, MongoDB, dan Redis.

Tiga hal yang menentukan bentuk modul ini:

1. **Agent hanya MEMBACA, dan hanya database proyeknya.** Permintaan user 17 Okt 2026:
   tidak boleh insert, update, maupun delete — perubahan data cukup diberi saran syntax.
   Ditegakkan tiga lapis: `classify_db_call` (dipakai lapisan izin, DENY di semua mode),
   pemeriksaan ulang di `execute`, dan koneksi yang dibuka read-only. Target koneksi
   hanya yang tertulis di .env proyek (`project_db_targets`) — host/database lain ditolak.
2. **Skema harus jadi PETA, bukan daftar.** Yang membuat analisa data mungkin adalah
   relasi antar tabel, indeks, dan perkiraan jumlah baris — bukan sekadar nama kolom.
3. **CLI eksternal tidak selalu ada.** `psql`/`mysql`/`mongosh` sering tidak terpasang di
   mesin pengembang, jadi driver Python dipakai sebagai jalur pertama bila tersedia.
"""

import os
import re
import json
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import unquote, urlparse
from tools.base import BaseTool, truncate_output

# Query yang lebih lama dari ini otomatis dijelaskan dengan EXPLAIN — pada titik itu
# pertanyaan user hampir selalu berubah dari "apa isinya" menjadi "kenapa lambat".
SLOW_QUERY_SECONDS = 2.0

MAX_ROWS = 50


# --------------------------------------------------------------- klasifikasi

_READ_ONLY_STARTERS = (
    "select", "show", "explain", "describe", "desc", "pragma", "with",
    "values", "table",
)

_DESTRUCTIVE = ("drop", "truncate", "alter", "grant", "revoke", "create user")

# Fungsi yang tampak seperti SELECT tetapi mengubah state, membaca file server, atau
# membuka koneksi ke database lain.
_SIDE_EFFECT_FUNCS = re.compile(
    r"\b(nextval|setval|pg_terminate_backend|pg_cancel_backend|pg_reload_conf"
    r"|pg_rotate_logfile|lo_import|lo_export|lo_unlink|pg_read_file|pg_read_binary_file"
    r"|pg_ls_dir|pg_sleep|dblink\w*|load_file|sys_exec|sys_eval|get_lock|release_lock"
    r"|sleep|benchmark)\s*\(",
)


def _strip_sql_noise(query: str) -> str:
    """Membuang komentar dan spasi agar kata kunci pertama benar-benar yang pertama."""
    text = re.sub(r"/\*.*?\*/", " ", str(query or ""), flags=re.S)
    text = re.sub(r"--[^\n]*", " ", text)
    text = re.sub(r"^\s*(?:#[^\n]*\n)+", " ", text)
    return text.strip()


def _strip_literals(text: str) -> str:
    """Isi string diganti kosong supaya `;` atau kata kunci di dalam string tidak menipu."""
    return re.sub(r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.)*\"", "''", text)


def _statements(query: str) -> List[str]:
    text = _strip_literals(_strip_sql_noise(query))
    return [part.strip() for part in text.split(";") if part.strip()]


def classify_sql(query: str) -> Optional[str]:
    """
    Menentukan apakah sebuah query mengubah data. None berarti aman (baca saja).

    Mengembalikan alasan yang bisa langsung ditampilkan ke user. Sengaja konservatif:
    apa pun yang tidak dikenali diperlakukan sebagai query tulis, karena salah menebak
    ke arah "aman" berarti data user berubah tanpa satu pun pertanyaan. SETIAP pernyataan
    diperiksa — `SELECT 1; DELETE FROM x` tidak boleh lolos karena kata pertamanya SELECT.
    """
    for statement in _statements(query):
        reason = _classify_statement(statement)
        if reason:
            return reason
    return None


def _classify_statement(text: str) -> Optional[str]:
    low = text.lower()
    first = re.split(r"[\s(]+", low, maxsplit=1)[0]

    for word in _DESTRUCTIVE:
        if low.startswith(word):
            return f"perintah {word.upper()} — MENGHAPUS atau MENGUBAH STRUKTUR database"

    if low.startswith("delete"):
        if " where " not in low:
            return "DELETE TANPA klausa WHERE — menghapus SELURUH isi tabel"
        return "menghapus baris (DELETE)"
    if low.startswith("update"):
        if " where " not in low:
            return "UPDATE TANPA klausa WHERE — mengubah SELURUH baris di tabel"
        return "mengubah baris (UPDATE)"
    if low.startswith(("insert", "replace", "merge", "upsert")):
        return "menambah/menimpa baris"
    if low.startswith("create"):
        return "membuat objek baru di database (CREATE)"

    # EXPLAIN ANALYZE benar-benar MENJALANKAN pernyataannya.
    if first == "explain":
        rest = re.sub(r"^explain\s+(\([^)]*\)\s*|(analyze|analyse|verbose|extended|"
                      r"partitions|format\s*=\s*\w+)\s+)*", "", low)
        if rest != low:
            inner = _classify_statement(rest)
            if inner:
                return f"EXPLAIN atas query tulis — {inner}"

    # 'WITH ... SELECT' aman; 'WITH ... DELETE' tidak.
    if first == "with" and re.search(r"\b(delete|update|insert|merge)\b", low):
        return "CTE yang berujung pada perubahan data"
    if first == "pragma" and "=" in low:
        return "PRAGMA yang mengubah pengaturan database"
    if first in ("select", "with") and re.search(r"\binto\s+(outfile|dumpfile)\b", low):
        return "SELECT INTO OUTFILE menulis file di server"
    if first == "select" and re.search(r"\binto\s+(?!@)", low):
        return "SELECT INTO membuat tabel baru"
    match = _SIDE_EFFECT_FUNCS.search(low)
    if match:
        return f"fungsi {match.group(1)}() mengubah state atau keluar dari database"

    if first in _READ_ONLY_STARTERS:
        return None
    return f"perintah '{first}' tidak dikenali sebagai query baca"


def is_destructive_sql(query: str) -> bool:
    """True untuk perintah yang tidak bisa dibatalkan — tetap dikonfirmasi di mode --yolo."""
    reason = classify_sql(query)
    if not reason:
        return False
    return "MENGHAPUS" in reason or "SELURUH" in reason


# Daftar IZIN, bukan larangan: method tulis MongoDB terus bertambah tiap versi.
_MONGO_READ_METHODS = {
    "find", "findone", "aggregate", "countdocuments", "estimateddocumentcount", "count",
    "distinct", "getindexes", "stats", "getcollectionnames", "getcollectioninfos",
    "getcollection", "getname", "limit", "skip", "sort", "project", "projection",
    "toarray", "map", "foreach", "filter", "pretty", "explain", "hint", "itcount", "size",
    "length", "hasnext", "next", "batchsize", "maxtimems", "collation", "comment", "join",
    "keys", "values", "includes", "slice", "reduce", "tostring", "stringify", "log",
    "print", "printjson", "datasize", "storagesize", "totalindexsize", "iscapped",
}
_MONGO_FORBIDDEN = re.compile(
    r"\$out\b|\$merge\b|\$function\b|\$accumulator\b|\$where\b|getsiblingdb|getmongo"
    r"|admincommand|runcommand|\beval\b|^\s*use\s|\bmongo\s*\(|\bconnect\s*\(|\bload\s*\("
    r"|\brequire\s*\(|\bprocess\b|\bfs\.",
    re.M,
)
_REDIS_READ = {
    "get", "mget", "strlen", "getrange", "exists", "type", "ttl", "pttl", "keys", "scan",
    "dbsize", "info", "ping", "hget", "hmget", "hgetall", "hkeys", "hvals", "hlen",
    "hexists", "hscan", "lrange", "llen", "lindex", "smembers", "sismember", "scard",
    "sscan", "zrange", "zrevrange", "zrangebyscore", "zcard", "zscore", "zcount", "zrank",
    "zscan", "xrange", "xrevrange", "xlen", "bitcount", "getbit", "pfcount", "geopos",
    "geodist", "time",
}


def classify_nosql(db_type: str, query: str) -> Optional[str]:
    text = str(query or "")
    if db_type in ("mongo", "mongodb"):
        low = text.lower()
        bad = _MONGO_FORBIDDEN.search(low)
        if bad:
            return f"MongoDB '{bad.group(0).strip()}' mengubah data atau keluar dari database proyek"
        for method in re.findall(r"\.\s*([A-Za-z_$][\w$]*)\s*\(", text):
            if method.lower() not in _MONGO_READ_METHODS:
                return f"operasi MongoDB '{method}' bukan operasi baca"
        return None
    if db_type == "redis":
        first = text.strip().split()[0].lower() if text.strip() else ""
        if first not in _REDIS_READ:
            return f"perintah Redis '{first.upper()}' bukan perintah baca"
        return None
    return None


def classify_db_call(db_type: str, query: str) -> Optional[str]:
    """Satu pintu untuk lapisan izin: alasan perlu konfirmasi, atau None."""
    kind = _normalize_kind(db_type)
    if kind in ("mongodb", "redis"):
        return classify_nosql(kind, query)
    return classify_sql(query)


def _normalize_kind(db_type: str) -> str:
    kind = str(db_type or "").strip().lower()
    return {"mongo": "mongodb", "mariadb": "mysql", "pgsql": "postgres",
            "postgresql": "postgres", "sqlite3": "sqlite"}.get(kind, kind)


# ------------------------------------------------------- database proyek

@dataclass(frozen=True)
class DbTarget:
    kind: str                   # mysql | postgres | sqlite | mongodb | redis
    host: str
    port: Optional[int]
    db_name: Optional[str]      # untuk sqlite: path file absolut; redis: nomor db
    user: Optional[str]
    password: Optional[str]
    source: str                 # file .env asalnya, untuk pesan galat

    def describe(self) -> str:
        where = self.db_name if self.kind == "sqlite" else f"{self.host}:{self.port or '-'}/{self.db_name or '-'}"
        return f"{self.kind} {where} (dari {self.source})"


_DEFAULT_PORT = {"mysql": 3306, "postgres": 5432, "mongodb": 27017, "redis": 6379}
_ENV_SKIP_DIRS = {".git", "node_modules", "vendor", ".venv", "venv", "target", "build"}


def _env_files(workspace_path: str) -> List[str]:
    """.env di akar proyek dan satu tingkat di bawahnya (monorepo). Bukan .env.example."""
    found = []
    root = os.path.abspath(workspace_path)
    candidates = [root] + [os.path.join(root, d) for d in sorted(os.listdir(root))
                           if d not in _ENV_SKIP_DIRS and os.path.isdir(os.path.join(root, d))
                           ] if os.path.isdir(root) else []
    for folder in candidates:
        path = os.path.join(folder, ".env")
        if os.path.isfile(path):
            found.append(path)
    return found


def _parse_env(path: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:]
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.split(" #", 1)[0].strip().strip("'\"")
                values[k.strip().upper()] = v
    except OSError:
        pass
    return values


def _port(value) -> Optional[int]:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _target_from_url(url: str, env_dir: str, source: str) -> Optional[DbTarget]:
    parsed = urlparse(url)
    scheme = parsed.scheme.split("+")[0].lower()
    kind = _normalize_kind({"postgres": "postgres", "mongodb": "mongodb", "rediss": "redis",
                            "file": "sqlite"}.get(scheme, scheme))
    if kind not in ("mysql", "postgres", "mongodb", "redis", "sqlite"):
        return None
    if kind == "sqlite":
        raw = unquote(parsed.path or parsed.netloc)
        return DbTarget("sqlite", "", None, os.path.normpath(os.path.join(env_dir, raw)),
                        None, None, source)
    return DbTarget(kind, parsed.hostname or "localhost", parsed.port or _DEFAULT_PORT[kind],
                    unquote(parsed.path.lstrip("/")) or None,
                    unquote(parsed.username) if parsed.username else None,
                    unquote(parsed.password) if parsed.password else None, source)


def project_db_targets(workspace_path: str) -> List[DbTarget]:
    """
    Semua database yang dipakai proyek, menurut .env-nya. SATU-SATUNYA sumber target
    koneksi: variabel lingkungan OS sengaja tidak dibaca — isinya bisa milik proyek lain
    (atau aj-bot sendiri), dan agent tidak boleh menyentuh database selain milik proyek.
    """
    targets: List[DbTarget] = []
    for path in _env_files(workspace_path):
        env = _parse_env(path)
        env_dir = os.path.dirname(path)
        source = os.path.relpath(path, workspace_path)
        get = lambda *keys: next((env[k] for k in keys if env.get(k)), None)  # noqa: E731

        conn = _normalize_kind(env.get("DB_CONNECTION", ""))
        if conn == "sqlite":
            db = get("DB_DATABASE") or os.path.join("database", "database.sqlite")
            targets.append(DbTarget("sqlite", "", None,
                                    os.path.normpath(os.path.join(env_dir, db)), None, None, source))
        elif get("DB_HOST", "DB_DATABASE", "DB_NAME"):
            port = _port(get("DB_PORT"))
            kind = conn if conn in _DEFAULT_PORT else {5432: "postgres", 27017: "mongodb"}.get(port, "mysql")
            targets.append(DbTarget(kind, get("DB_HOST") or "localhost", port or _DEFAULT_PORT[kind],
                                    get("DB_DATABASE", "DB_NAME"), get("DB_USERNAME", "DB_USER"),
                                    get("DB_PASSWORD", "DB_PASS"), source))
        if get("POSTGRES_DB", "POSTGRES_USER"):
            targets.append(DbTarget("postgres", get("POSTGRES_HOST") or "localhost",
                                    _port(get("POSTGRES_PORT")) or 5432,
                                    get("POSTGRES_DB") or get("POSTGRES_USER"),
                                    get("POSTGRES_USER"), get("POSTGRES_PASSWORD"), source))
        if get("MYSQL_DATABASE"):
            targets.append(DbTarget("mysql", get("MYSQL_HOST") or "localhost",
                                    _port(get("MYSQL_PORT")) or 3306, get("MYSQL_DATABASE"),
                                    get("MYSQL_USER"), get("MYSQL_PASSWORD"), source))
        if get("MONGO_HOST", "MONGO_DB", "MONGO_DATABASE", "MONGODB_DATABASE"):
            targets.append(DbTarget("mongodb", get("MONGO_HOST") or "localhost",
                                    _port(get("MONGO_PORT")) or 27017,
                                    get("MONGO_DB", "MONGO_DATABASE", "MONGODB_DATABASE"),
                                    get("MONGO_USER", "MONGO_INITDB_ROOT_USERNAME"),
                                    get("MONGO_PASSWORD", "MONGO_INITDB_ROOT_PASSWORD"), source))
        if get("REDIS_HOST", "REDIS_PORT") and not get("REDIS_URL"):
            targets.append(DbTarget("redis", get("REDIS_HOST") or "localhost",
                                    _port(get("REDIS_PORT")) or 6379, get("REDIS_DB") or "0",
                                    None, get("REDIS_PASSWORD"), source))
        for key in ("DATABASE_URL", "DB_URL", "MONGO_URI", "MONGODB_URI", "MONGO_URL",
                    "MONGODB_URL", "REDIS_URL"):
            if env.get(key):
                target = _target_from_url(env[key], env_dir, source)
                if target:
                    targets.append(target)
    return targets


def _same_host(a: str, b: str) -> bool:
    local = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
    a, b = str(a).strip().lower(), str(b).strip().lower()
    return a == b or (a in local and b in local)


def resolve_project_db(workspace_path: str, db_type: str, kwargs: dict) -> Tuple[Optional[DbTarget], str]:
    """
    Target koneksi untuk satu pemanggilan tool, atau (None, alasan penolakan).

    host/port/db_name dari model hanya boleh MEMILIH di antara database proyek — tidak
    menunjuk ke tempat lain. user/password boleh diberikan (mis. user menyebutkannya di
    chat) karena tidak mengubah database mana yang disentuh.
    """
    kind = _normalize_kind(db_type)
    all_targets = project_db_targets(workspace_path)
    targets = [t for t in all_targets if t.kind == kind]
    known = "; ".join(t.describe() for t in all_targets) or "tidak ada"
    if not targets:
        return None, (f"Ditolak: proyek ini tidak memakai database {kind or '?'} menurut .env-nya "
                      f"(database proyek: {known}). Agent hanya boleh mengakses database yang "
                      f"dipakai proyek ini.")
    want_host, want_port, want_db = kwargs.get("host"), _port(kwargs.get("port")), kwargs.get("db_name")
    for t in targets:
        if want_host and not _same_host(want_host, t.host):
            continue
        if want_port and t.port and want_port != t.port:
            continue
        if want_db and t.db_name and str(want_db) != str(t.db_name):
            continue
        if not t.db_name:
            return None, (f"Ditolak: nama database proyek tidak tertulis di {t.source} — tanpa "
                          f"itu koneksi bisa menyentuh database lain di server yang sama.")
        return DbTarget(t.kind, t.host, t.port, t.db_name, kwargs.get("user") or t.user,
                        kwargs.get("password") or t.password, t.source), ""
    asked = want_db or want_host or want_port
    return None, (f"Ditolak: '{asked}' bukan database proyek ini (database proyek: {known}). "
                  f"Agent tidak boleh menyentuh database lain.")


def mysql_qualifiers(query: str) -> set:
    """
    Awalan `x.` setelah FROM/JOIN/IN di query MySQL, plus `SHOW ... FROM x`. Di MySQL
    awalan itu bisa berarti database lain — atau sekadar alias tabel. Pemanggil
    mencocokkannya dengan SHOW DATABASES supaya alias tidak ikut ditolak. (Di PostgreSQL
    awalan = schema; lintas database di sana butuh dblink, yang sudah ditolak.)
    """
    text = _strip_literals(_strip_sql_noise(query)).lower()
    found = set(re.findall(r"\b(?:from|join|in)\s+`?(\w+)`?\s*\.\s*`?\w+", text))
    found.update(re.findall(r"\bshow\s+[\w\s]*?\b(?:from|in)\s+`?(\w+)`?", text))
    return found


# ------------------------------------------------------------- eksekusi SQL

# Kolom rahasia: isinya tidak boleh masuk context model maupun log aktivitas. Yang
# dibutuhkan untuk menilai kebenaran data hanyalah BENTUKNYA — sudah di-hash atau masih
# teks polos — jadi itu yang ditampilkan sebagai gantinya.
# Dicocokkan per KATA nama kolom (snake_case/camelCase), bukan substring: 'passport_no',
# 'compass', dan 'tokens_used' bukan rahasia.
_SENSITIVE_WORDS = {"password", "passwd", "pwd", "pass", "secret", "token", "salt", "otp",
                    "cvv", "pin", "credential", "credentials", "passphrase"}
_SENSITIVE_COMPOUNDS = ("apikey", "privatekey", "creditcard", "cardnumber")
_HASH_SHAPES = (
    (re.compile(r"^\$2[abxy]?\$\d\d\$[./A-Za-z0-9]{53}$"), "bcrypt"),
    (re.compile(r"^\$argon2(id|i|d)\$"), "argon2"),
    (re.compile(r"^(pbkdf2|scrypt)[:$_]"), "pbkdf2/scrypt"),
    (re.compile(r"^\$[56]\$"), "sha-crypt"),
    (re.compile(r"^[0-9a-fA-F]{32}$"), "md5? (lemah)"),
    (re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$|^[0-9a-fA-F]{128}$"), "sha hex (lemah)"),
)


def is_sensitive_column(name: str) -> bool:
    words = [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", str(name or ""))]
    joined = "".join(words)
    return bool(_SENSITIVE_WORDS.intersection(words)) or any(k in joined for k in _SENSITIVE_COMPOUNDS)


def mask_sensitive(value) -> str:
    """Pengganti nilai kolom rahasia: bentuknya, tanpa isinya. Muat di lebar kolom 40."""
    if value is None:
        return "NULL"
    return f"<rahasia: {secret_shape(value)}>"


def secret_shape(value) -> str:
    text = str(value)
    for pattern, label in _HASH_SHAPES:
        if pattern.search(text):
            return label
    return f"POLOS {len(text)} char"


def _format_rows(columns: List[str], rows: List[tuple], title: str) -> str:
    if not rows:
        return f"=== {title} ===\nKolom: {', '.join(columns) or '(tidak ada)'}\n(0 baris)"
    widths = [len(c) for c in columns]
    secret = [is_sensitive_column(c) for c in columns]
    text_rows = []
    for row in rows:
        cells = [mask_sensitive(v) if i < len(secret) and secret[i]
                 else ("NULL" if v is None else str(v)) for i, v in enumerate(row)]
        text_rows.append(cells)
        for i, cell in enumerate(cells[:len(widths)]):
            widths[i] = min(40, max(widths[i], len(cell)))

    header = " | ".join(c[:widths[i]].ljust(widths[i]) for i, c in enumerate(columns))
    sep = "-+-".join("-" * w for w in widths)
    body = "\n".join(
        " | ".join(cell[:widths[i]].ljust(widths[i]) for i, cell in enumerate(cells[:len(widths)]))
        for cells in text_rows
    )
    note = f"\n[dibatasi {MAX_ROWS} baris]" if len(rows) >= MAX_ROWS else ""
    return f"=== {title} ===\n{header}\n{sep}\n{body}\n({len(rows)} baris){note}"


def _pg_connect(host, port, db_name, user, password):
    """Koneksi Postgres lewat driver Python. None bila drivernya tidak terpasang."""
    for module in ("psycopg", "psycopg2"):
        try:
            drv = __import__(module)
        except ImportError:
            continue
        # Read-only di sisi server: lapis terakhir bila classify_sql kebobolan.
        return drv.connect(host=host, port=port, dbname=db_name or "postgres",
                           user=user, password=password, connect_timeout=10,
                           options="-c default_transaction_read_only=on")
    return None


def _mysql_connect(host, port, db_name, user, password):
    for module, kwargs_name in (("pymysql", "database"), ("MySQLdb", "db")):
        try:
            drv = __import__(module)
        except ImportError:
            continue
        kwargs = {"host": host, "port": int(port), "user": user,
                  "passwd" if module == "MySQLdb" else "password": password,
                  "connect_timeout": 10}
        if db_name:
            kwargs[kwargs_name] = db_name
        conn = drv.connect(**kwargs)
        # Read-only di sisi server: lapis terakhir bila classify_sql kebobolan.
        conn.cursor().execute("SET SESSION TRANSACTION READ ONLY")
        return conn
    return None


def _sqlite_connect(abs_path: str, timeout: int = 10):
    """SQLite dibuka mode=ro: penulisan gagal di tingkat file, apa pun query-nya."""
    return sqlite3.connect(Path(abs_path).as_uri() + "?mode=ro", uri=True, timeout=timeout)


def _run_dbapi(conn, query: str, title: str) -> str:
    """Menjalankan query lewat koneksi DB-API apa pun (Postgres/MySQL/SQLite)."""
    started = time.time()
    try:
        cursor = conn.cursor()
        cursor.execute(query)
        if cursor.description:
            columns = [d[0] for d in cursor.description]
            rows = cursor.fetchmany(MAX_ROWS)
            out = _format_rows(columns, rows, title)
        else:
            # Tidak pernah commit: koneksi ini hanya untuk membaca.
            conn.rollback()
            out = "OK: query dieksekusi (tanpa hasil baris)."
        elapsed = time.time() - started
        if elapsed > SLOW_QUERY_SECONDS:
            out += f"\n\n⏱ Query ini butuh {elapsed:.1f} detik." + _explain_hint(conn, query)
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:
        pass


def _explain_hint(conn, query: str) -> str:
    """
    Ringkasan rencana eksekusi untuk query lambat.

    Ditempelkan otomatis karena begitu sebuah query terasa lambat, pertanyaan yang
    sebenarnya bukan lagi "apa isinya" melainkan "kenapa lambat" — dan jawabannya
    hampir selalu ada di baris pertama EXPLAIN.
    """
    if not str(query).strip().lower().startswith("select"):
        return ""
    try:
        cursor = conn.cursor()
        cursor.execute(f"EXPLAIN {query}")
        rows = cursor.fetchmany(10)
    except Exception:
        return ""
    plan = "\n".join(" ".join(str(c) for c in row) for row in rows)
    flags = []
    low = plan.lower()
    if "seq scan" in low or "full table scan" in low or "type: all" in low:
        flags.append("ada SEQ/FULL SCAN — kemungkinan indeks belum dipakai")
    if "filesort" in low or "temporary" in low:
        flags.append("ada filesort/temp table — ORDER BY atau GROUP BY tanpa indeks")
    tail = ("\nIndikasi: " + "; ".join(flags)) if flags else ""
    return f"\nRencana eksekusi:\n{plan[:1200]}{tail}"


# ---------------------------------------------------------------- db_query

class DatabaseQueryTool(BaseTool):
    """Tool untuk menjalankan kueri/perintah ke database SQL atau NoSQL."""

    @property
    def name(self) -> str:
        return "db_query"

    @property
    def description(self) -> str:
        return (
            "MEMBACA database proyek ini (SQLite, PostgreSQL, MySQL/MariaDB, MongoDB, Redis) — hanya "
            "database yang tertulis di .env proyek. Hanya query baca: SELECT/SHOW/EXPLAIN, MongoDB "
            "find/aggregate/countDocuments, Redis GET/SCAN/HGETALL dsb. INSERT/UPDATE/DELETE/DDL dan "
            "operasi tulis lain SELALU DITOLAK — bila perubahan data diperlukan, tuliskan query-nya "
            "sebagai saran untuk user. Host/database di luar .env proyek juga ditolak."
        )

    @property
    def mutates(self) -> bool:
        # Konservatif di tingkat tool: apakah SEBUAH pemanggilan benar-benar mengubah
        # data ditentukan `classify_sql` pada argumennya (lihat lapisan izin di cli.py),
        # tetapi tool ini secara umum MAMPU mengubah state dan tidak boleh masuk daftar
        # tool baca-saja.
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "db_type": {
                    "type": "string",
                    "description": "Tipe database: 'sqlite', 'postgres', 'mysql', 'mongodb', atau 'redis'.",
                },
                "query": {
                    "type": "string",
                    "description": "Perintah query SQL atau NoSQL (mis. 'SELECT * FROM users LIMIT 5;', 'db.users.find().limit(5)', 'KEYS *').",
                },
                "db_name": {
                    "type": "string",
                    "description": "Nama file database SQLite atau nama database Postgres/MySQL/MongoDB.",
                },
                "user": {"type": "string", "description": "Username database (opsional jika ada di .env)."},
                "password": {"type": "string", "description": "Password database (opsional jika ada di .env)."},
                "host": {"type": "string", "description": "Host database (default: localhost)."},
                "port": {"type": "integer", "description": "Port database (opsional, default menyesuaikan db_type)."},
            },
            "required": ["db_type", "query"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        query = str(kwargs.get("query", ""))[:200]
        reason = classify_db_call(kwargs.get("db_type", ""), kwargs.get("query", ""))
        tag = f"[{reason}] " if reason else "[baca saja] "
        return f"{tag}{query}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        db_type = _normalize_kind(kwargs.get("db_type", ""))
        query = str(kwargs.get("query", "")).strip()
        if not query:
            return "Error: Parameter 'query' wajib diisi."

        # Diperiksa lagi di sini, bukan hanya di lapisan izin: app.py dan pemanggil lain
        # menjalankan tool ini tanpa melewati cli.py.
        why = classify_db_call(db_type, query)
        if why:
            return (f"Ditolak: {why}. Agent hanya boleh MEMBACA database. Tuliskan query ini "
                    f"sebagai saran untuk dijalankan user sendiri.")

        if db_type == "sqlite":
            return self._query_sqlite(workspace_path, kwargs.get("db_name"), query)
        if db_type not in ("postgres", "mysql", "mongodb", "redis"):
            return (f"Error: Tipe database '{db_type}' tidak didukung. "
                    f"Pilihan valid: sqlite, postgres, mysql, mariadb, mongodb, redis.")

        target, err = resolve_project_db(workspace_path, db_type, kwargs)
        if not target:
            return err
        args = (target.host, target.port, target.db_name, target.user, target.password, query)
        if db_type == "postgres":
            return self._query_postgres(*args)
        if db_type == "mysql":
            return self._query_mysql(*args)
        if db_type == "mongodb":
            return self._query_mongo(*args)
        return self._query_redis(target.host, target.port, target.password, query,
                                 db_index=target.db_name)

    # ------------------------------------------------------------- sqlite

    @staticmethod
    def find_sqlite_file(workspace_path: str, db_name: Optional[str]) -> Tuple[Optional[str], str]:
        """Lokasi file SQLite, atau (None, pesan error) bila tidak ketemu."""
        if not db_name:
            candidates = []
            for root, dirs, files in os.walk(workspace_path):
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "venv", "__pycache__")]
                for f in files:
                    if f.endswith((".db", ".sqlite", ".sqlite3")):
                        candidates.append(os.path.join(root, f))
            if not candidates:
                return None, ("Error: Tidak menemukan file SQLite (.db / .sqlite) di workspace. "
                              "Harap tentukan 'db_name' (path file SQLite).")
            db_name = candidates[0]

        abs_path = os.path.normpath(os.path.abspath(os.path.expanduser(db_name)) if os.path.isabs(db_name)
                                    else os.path.join(workspace_path, db_name))
        workspace = os.path.normpath(os.path.abspath(workspace_path))
        declared = {t.db_name for t in project_db_targets(workspace_path) if t.kind == "sqlite"}
        if not abs_path.startswith(workspace + os.sep) and abs_path not in declared:
            return None, (f"Ditolak: '{abs_path}' di luar folder proyek dan tidak tertulis di .env "
                          f"proyek. Agent tidak boleh menyentuh database lain.")
        if not os.path.isfile(abs_path):
            return None, f"Error: File database SQLite '{abs_path}' tidak ditemukan."
        return abs_path, ""

    def _query_sqlite(self, workspace_path: str, db_name: Optional[str], query: str) -> str:
        abs_path, err = self.find_sqlite_file(workspace_path, db_name)
        if not abs_path:
            return err
        try:
            conn = _sqlite_connect(abs_path)
            return _run_dbapi(conn, query, f"SQLite {os.path.basename(abs_path)}")
        except Exception as e:
            return f"Error SQLite: {e}"

    # ----------------------------------------------------------- postgres

    def _query_postgres(self, host, port, db_name, user, password, query: str) -> str:
        # Password boleh kosong: Postgres lokal sering memakai trust auth atau ~/.pgpass
        # (DATABASE_URL=postgres://postgres@localhost/db). Menolak di sini berarti
        # menyuruh model menanyakan password yang memang tidak ada. Bila server betul
        # menuntutnya, _pg_connect_error yang meminta kredensial ke user.
        if not user:
            return (
                "⚠️ OTENTIKASI DIBUTUHKAN: Username PostgreSQL tidak ditemukan di .env proyek. "
                "Harap BERHENTI dan TANYAKAN KREDENSIAL (User dan Password) kepada user di chat "
                "sebelum memanggil tool ini lagi."
            )
        db_name = db_name or "postgres"

        try:
            conn = _pg_connect(host, port, db_name, user, password)
        except Exception as e:
            return _pg_connect_error(e)
        if conn is not None:
            try:
                return _run_dbapi(conn, query, f"PostgreSQL {db_name}")
            except Exception as e:
                return f"Error PostgreSQL: {e}"

        env = os.environ.copy()
        if password:
            env["PGPASSWORD"] = password
        env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        # -w: jangan pernah menunggu prompt password — tanpa TTY prosesnya menggantung
        # sampai timeout alih-alih melaporkan bahwa kredensial dibutuhkan.
        cmd = ["psql", "-w", "-h", str(host), "-p", str(port), "-U", user, "-d", db_name, "-c", query]
        try:
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                return f"=== Hasil Query PostgreSQL ({db_name}) ===\n" + truncate_output(res.stdout)
            return f"Error PostgreSQL (psql): {res.stderr}"
        except FileNotFoundError:
            return ("Error: driver Python (psycopg/psycopg2) tidak terpasang DAN CLI 'psql' tidak ada. "
                    "Pasang salah satunya: `pip install psycopg[binary]` atau `apt install postgresql-client`.")
        except Exception as e:
            return f"Error PostgreSQL: {e}"

    # -------------------------------------------------------------- mysql

    def _query_mysql(self, host, port, db_name, user, password, query: str) -> str:
        if not user or not password:
            return (
                "⚠️ OTENTIKASI DIBUTUHKAN: Kredensial MySQL (User & Password) belum lengkap/ditemukan. "
                "Harap BERHENTI dan TANYAKAN KREDENSIAL (User dan Password) kepada user di chat "
                "sebelum memanggil tool ini lagi."
            )
        try:
            conn = _mysql_connect(host, port, db_name, user, password)
        except Exception as e:
            return f"Error MySQL (driver): {e}"
        qualifiers = mysql_qualifiers(query) - {str(db_name).lower(), "information_schema"}
        if conn is not None:
            try:
                if qualifiers:
                    cur = conn.cursor()
                    cur.execute("SHOW DATABASES")
                    foreign = qualifiers & {str(r[0]).lower() for r in cur.fetchall()}
                    if foreign:
                        conn.close()
                        return (f"Ditolak: query menyentuh database lain ({', '.join(sorted(foreign))}). "
                                f"Agent hanya boleh membaca database proyek '{db_name}'.")
                return _run_dbapi(conn, query, f"MySQL {db_name or 'server'}")
            except Exception as e:
                return f"Error MySQL: {e}"

        if qualifiers:
            return (f"Ditolak: query memakai awalan {', '.join(sorted(qualifiers))}. — tanpa driver "
                    f"pymysql tidak bisa dipastikan itu bukan database lain. Tulis tanpa awalan.")
        cmd = ["mysql", "-h", str(host), "-P", str(port), "-u", user, f"-p{password}",
               "-e", "SET SESSION TRANSACTION READ ONLY; " + query]
        if db_name:
            cmd.append(db_name)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                return f"=== Hasil Query MySQL ({db_name or 'server'}) ===\n" + truncate_output(res.stdout)
            return f"Error MySQL: {res.stderr}"
        except FileNotFoundError:
            return ("Error: driver Python (pymysql) tidak terpasang DAN CLI 'mysql' tidak ada. "
                    "Pasang salah satunya: `pip install pymysql` atau `apt install mysql-client`.")
        except Exception as e:
            return f"Error MySQL: {e}"

    # ------------------------------------------------------------- nosql

    def _query_mongo(self, host, port, db_name, user, password, query: str) -> str:
        db_name = db_name or "test"
        uri_auth = f"{user}:{password}@" if (user and password) else ""
        uri = f"mongodb://{uri_auth}{host}:{port}/{db_name}"
        try:
            res = subprocess.run(["mongosh", uri, "--quiet", "--eval", query],
                                 capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                return f"=== Hasil Query MongoDB ({db_name}) ===\n" + truncate_output(res.stdout)
            return f"Error MongoDB (mongosh): {res.stderr}"
        except FileNotFoundError:
            return "Error: CLI 'mongosh' tidak terpasang di sistem."
        except Exception as e:
            return f"Error MongoDB: {e}"

    def _query_redis(self, host, port, password, query: str, db_index=None) -> str:
        cmd = ["redis-cli", "-h", str(host), "-p", str(port)]
        if db_index not in (None, ""):
            cmd.extend(["-n", str(db_index)])
        if password:
            cmd.extend(["-a", password])
        cmd.extend(query.split())
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return "=== Hasil Query Redis ===\n" + truncate_output(res.stdout)
            return f"Error Redis: {res.stderr}"
        except FileNotFoundError:
            return "Error: CLI 'redis-cli' tidak terpasang di sistem."
        except Exception as e:
            return f"Error Redis: {e}"


# --------------------------------------------------------------- db_schema

# Skema jarang berubah dalam satu sesi, dan hasilnya besar. Menghitungnya ulang berarti
# membakar context yang sama berkali-kali — pola yang persis sama dengan blok skill.
_schema_cache: Dict[str, str] = {}


class GetDatabaseSchemaTool(BaseTool):
    """Memetakan struktur database: tabel, kolom, relasi, indeks, dan ukuran."""

    @property
    def name(self) -> str:
        return "db_schema"

    @property
    def description(self) -> str:
        return (
            "Memetakan struktur database: daftar tabel/koleksi, kolom beserta tipenya, PRIMARY KEY, "
            "FOREIGN KEY (relasi antar tabel), indeks, dan perkiraan jumlah baris per tabel. "
            "Panggil ini SEBELUM menulis query atau mengubah kode ORM — relasi dan indeks yang "
            "menentukan query mana yang benar dan mana yang lambat."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "db_type": {
                    "type": "string",
                    "description": "Tipe database: 'sqlite', 'postgres', 'mysql', 'mongodb', atau 'redis'.",
                },
                "db_name": {"type": "string", "description": "Nama file SQLite atau nama database."},
                "user": {"type": "string", "description": "Username database."},
                "password": {"type": "string", "description": "Password database."},
                "host": {"type": "string", "description": "Host database."},
                "port": {"type": "integer", "description": "Port database."},
            },
            "required": ["db_type"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        db_type = _normalize_kind(kwargs.get("db_type", ""))
        if db_type == "sqlite":
            cache_key = f"sqlite|{workspace_path}|{kwargs.get('db_name')}"
        elif db_type in ("postgres", "mysql", "mongodb", "redis"):
            target, err = resolve_project_db(workspace_path, db_type, kwargs)
            if not target:
                return err
            cache_key = f"{db_type}|{target.host}|{target.port}|{target.db_name}"
        else:
            return f"Error: Tipe database '{db_type}' tidak dikenal."
        if cache_key in _schema_cache:
            return _schema_cache[cache_key] + "\n[dari cache sesi ini]"

        if db_type == "sqlite":
            out = self._sqlite_schema(workspace_path, kwargs.get("db_name"))
        elif db_type == "postgres":
            out = self._pg_schema(target)
        elif db_type == "mysql":
            out = DatabaseQueryTool()._query_mysql(
                target.host, target.port, target.db_name, target.user, target.password,
                _MYSQL_SCHEMA_QUERY.format(db=target.db_name.replace("'", "''")))
        elif db_type == "mongodb":
            out = DatabaseQueryTool().execute(
                workspace_path, **{**kwargs, "db_type": "mongodb",
                                   "query": "db.getCollectionNames().map(c => c + ' (' + "
                                            "db[c].countDocuments() + ' dok)')"})
        else:
            out = DatabaseQueryTool().execute(
                workspace_path, **{**kwargs, "db_type": "redis", "query": "INFO keyspace"})

        if not out.startswith("Error") and not out.startswith("⚠️"):
            _schema_cache[cache_key] = out
        return out

    # ----------------------------------------------------------- postgres

    @staticmethod
    def _pg_schema(target: "DbTarget") -> str:
        """
        Peta skema Postgres dari pg_catalog, sejajar dengan versi SQLite.

        Versi sebelumnya (information_schema.columns, satu baris per kolom) hanya melihat
        schema 'public', menulis "FOREIGN KEY" tanpa tabel tujuannya, membuang panjang
        varchar/presisi numeric, dan tidak memuat indeks maupun jumlah baris — padahal
        justru itu yang dibutuhkan untuk memeriksa apakah kode cocok dengan datanya.
        """
        if not target.user:
            return DatabaseQueryTool()._query_postgres(
                target.host, target.port, target.db_name, target.user, target.password, "")
        try:
            conn = _pg_connect(target.host, target.port, target.db_name, target.user, target.password)
        except Exception as e:
            return _pg_connect_error(e)
        if conn is None:
            # Tanpa driver Python: daftar kolom via psql masih lebih baik daripada tidak ada.
            return DatabaseQueryTool()._query_postgres(
                target.host, target.port, target.db_name, target.user, target.password,
                _PG_SCHEMA_QUERY)
        try:
            cur = conn.cursor()
            cur.execute(_PG_RELATIONS_QUERY)
            rels = cur.fetchall()           # oid, schema, name, relkind, reltuples
            if not rels:
                return f"=== Skema PostgreSQL {target.db_name} ===\n0 tabel (database kosong)."
            oids = [r[0] for r in rels]
            label = {r[0]: (r[2] if r[1] == "public" else f"{r[1]}.{r[2]}") for r in rels}

            cur.execute(_PG_COLUMNS_QUERY, (oids,))
            columns: Dict[int, list] = {}
            for relid, attnum, name, ctype, notnull in cur.fetchall():
                columns.setdefault(relid, []).append([attnum, name, ctype, notnull, []])

            cur.execute(_PG_CONSTRAINTS_QUERY, (oids,))
            constraints = cur.fetchall()    # conrelid, contype, conkey, ref_label, ref_cols
            for relid, contype, conkey, ref_label, ref_cols in constraints:
                cols = {c[0]: c for c in columns.get(relid, [])}
                for i, attnum in enumerate(conkey or []):
                    col = cols.get(attnum)
                    if not col:
                        continue
                    if contype == "p":
                        col[4].append("PK")
                    elif contype == "u" and len(conkey) == 1:
                        col[4].append("UNIQUE")
                    elif contype == "f":
                        ref = ref_cols[i] if ref_cols and i < len(ref_cols) else "?"
                        col[4].append(f"→ {ref_label}.{ref}")

            cur.execute(_PG_INDEXES_QUERY, (oids,))
            indexes: Dict[int, list] = {}
            for relid, name, unique in cur.fetchall():
                indexes.setdefault(relid, []).append(f"{name}{' UNIQUE' if unique else ''}")

            kinds = {"r": "", "p": " [partitioned]", "v": " [view]", "m": " [materialized view]"}
            blocks = [f"=== Skema PostgreSQL {target.db_name} ===", f"{len(rels)} relasi", ""]
            for oid, _schema, _name, relkind, reltuples in rels:
                rows = _pg_row_count(conn, label[oid], relkind, reltuples)
                parts = []
                for _attnum, name, ctype, notnull, tags in columns.get(oid, []):
                    keys = [t for t in tags if not t.startswith("→")]
                    if notnull and "PK" not in keys:
                        keys.append("NOT NULL")
                    refs = [t for t in tags if t.startswith("→")]
                    parts.append(" ".join([name, ctype] + keys + refs))
                blocks.append(f"{label[oid]} ({rows} baris){kinds.get(relkind, '')}")
                blocks.append("  " + " | ".join(parts))
                if indexes.get(oid):
                    blocks.append(f"  index: {', '.join(indexes[oid])}")
                blocks.append("")
            return truncate_output("\n".join(blocks))
        except Exception as e:
            return f"Error PostgreSQL: {e}"
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------- sqlite

    def _sqlite_schema(self, workspace_path: str, db_name: Optional[str]) -> str:
        abs_path, err = DatabaseQueryTool.find_sqlite_file(workspace_path, db_name)
        if not abs_path:
            return err
        try:
            conn = _sqlite_connect(abs_path)
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name;")
            tables = [r[0] for r in cur.fetchall()]

            blocks = [f"=== Skema SQLite: {abs_path} ===", f"{len(tables)} tabel", ""]
            for table in tables:
                quoted = table.replace('"', '""')
                try:
                    cur.execute(f'SELECT COUNT(*) FROM "{quoted}"')
                    rows = cur.fetchone()[0]
                except Exception:
                    rows = "?"

                cur.execute(f'PRAGMA table_info("{quoted}")')
                cols = cur.fetchall()   # cid, name, type, notnull, dflt, pk
                cur.execute(f'PRAGMA foreign_key_list("{quoted}")')
                fks = {row[3]: (row[2], row[4]) for row in cur.fetchall()}  # from -> (table, to)
                cur.execute(f'PRAGMA index_list("{quoted}")')
                indexes = cur.fetchall()

                parts = []
                for _, name, ctype, notnull, _dflt, pk in cols:
                    tag = []
                    if pk:
                        tag.append("PK")
                    if notnull:
                        tag.append("NOT NULL")
                    piece = f"{name} {ctype or '?'}{(' ' + ' '.join(tag)) if tag else ''}"
                    if name in fks:
                        piece += f" → {fks[name][0]}.{fks[name][1]}"
                    parts.append(piece)

                blocks.append(f"{table} (≈{rows} baris)")
                blocks.append("  " + " | ".join(parts))
                if indexes:
                    idx_names = ", ".join(f"{i[1]}{' UNIQUE' if i[2] else ''}" for i in indexes)
                    blocks.append(f"  index: {idx_names}")
                blocks.append("")
            conn.close()
            return truncate_output("\n".join(blocks))
        except Exception as e:
            return f"Error SQLite: {e}"


_PG_SCHEMA_QUERY = """
SELECT c.table_name,
       c.column_name,
       c.data_type,
       c.is_nullable,
       (SELECT string_agg(tc.constraint_type, ',')
          FROM information_schema.key_column_usage kcu
          JOIN information_schema.table_constraints tc
            ON tc.constraint_name = kcu.constraint_name
         WHERE kcu.table_name = c.table_name
           AND kcu.column_name = c.column_name) AS constraints
  FROM information_schema.columns c
 WHERE c.table_schema = 'public'
 ORDER BY c.table_name, c.ordinal_position;
"""

_PG_RELATIONS_QUERY = """
SELECT c.oid, n.nspname, c.relname, c.relkind, c.reltuples
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p', 'v', 'm')
   AND NOT c.relispartition
   AND n.nspname NOT IN ('pg_catalog', 'information_schema')
   AND n.nspname NOT LIKE 'pg\\_%'
 ORDER BY n.nspname <> 'public', n.nspname, c.relname
"""

_PG_COLUMNS_QUERY = """
SELECT a.attrelid, a.attnum, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull
  FROM pg_attribute a
 WHERE a.attrelid = ANY(%s::oid[]) AND a.attnum > 0 AND NOT a.attisdropped
 ORDER BY a.attrelid, a.attnum
"""

_PG_CONSTRAINTS_QUERY = """
SELECT con.conrelid, con.contype, con.conkey,
       CASE WHEN rn.nspname = 'public' THEN rc.relname ELSE rn.nspname || '.' || rc.relname END,
       ARRAY(SELECT att.attname FROM unnest(con.confkey) WITH ORDINALITY k(attnum, ord)
               JOIN pg_attribute att ON att.attrelid = con.confrelid AND att.attnum = k.attnum
              ORDER BY k.ord)
  FROM pg_constraint con
  LEFT JOIN pg_class rc ON rc.oid = con.confrelid
  LEFT JOIN pg_namespace rn ON rn.oid = rc.relnamespace
 WHERE con.conrelid = ANY(%s::oid[]) AND con.contype IN ('p', 'u', 'f')
"""

_PG_INDEXES_QUERY = """
SELECT i.indrelid, ic.relname, i.indisunique
  FROM pg_index i
  JOIN pg_class ic ON ic.oid = i.indexrelid
 WHERE i.indrelid = ANY(%s::oid[])
 ORDER BY i.indrelid, ic.relname
"""

# Di bawah perkiraan ini COUNT(*) murah, dan angka pastinya lebih berguna: tabel yang
# belum pernah di-ANALYZE (umum di DB development) punya reltuples -1 alias "tidak tahu".
_PG_EXACT_COUNT_BELOW = 100_000


def _pg_row_count(conn, label: str, relkind: str, reltuples) -> str:
    if relkind == "v":
        return "?"  # menghitung view = menjalankan query-nya, bisa mahal
    estimate = float(reltuples if reltuples is not None else -1)
    if estimate >= _PG_EXACT_COUNT_BELOW:
        return f"≈{int(estimate)}"
    quoted = ".".join('"' + part.replace('"', '""') + '"' for part in label.split("."))
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM {quoted}")
        return str(cur.fetchone()[0])
    except Exception:
        _rollback(conn)
        return "?" if estimate < 0 else f"≈{int(estimate)}"


def _pg_connect_error(e: Exception) -> str:
    text = str(e)
    if "password authentication failed" in text or "no password supplied" in text:
        return (
            "⚠️ OTENTIKASI DIBUTUHKAN: PostgreSQL menolak kredensial yang ada "
            f"({text.strip().splitlines()[0]}). Harap BERHENTI dan TANYAKAN KREDENSIAL "
            "(User dan Password) kepada user di chat sebelum memanggil tool ini lagi."
        )
    return f"Error PostgreSQL (driver): {text}"


_MYSQL_SCHEMA_QUERY = """
SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_KEY
  FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA = '{db}'
 ORDER BY TABLE_NAME, ORDINAL_POSITION;
"""


# -------------------------------------------------------------- db_profile

class DatabaseProfileTool(BaseTool):
    """
    Profil statistik isi sebuah tabel.

    Ini yang membedakan "melihat data" dari "menganalisa data": pertanyaan seperti
    "kenapa laporan bulan ini janggal" dijawab oleh persentase NULL, jumlah nilai unik,
    dan sebaran nilai tersering — bukan oleh SELECT * LIMIT 5.
    """

    @property
    def name(self) -> str:
        return "db_profile"

    @property
    def description(self) -> str:
        return (
            "Membuat profil statistik isi sebuah tabel: jumlah baris, dan untuk tiap kolom — "
            "persentase NULL, jumlah nilai unik, min/max, serta nilai yang paling sering muncul. "
            "Pakai untuk menganalisa DATA (mencari anomali, kolom kosong, kardinalitas), bukan "
            "sekadar melihat isinya. Untuk struktur/relasi pakai db_schema."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "db_type": {"type": "string", "description": "'sqlite', 'postgres', atau 'mysql'."},
                "table": {"type": "string", "description": "Nama tabel yang diprofilkan."},
                "db_name": {"type": "string", "description": "Nama file SQLite atau nama database."},
                "user": {"type": "string", "description": "Username database."},
                "password": {"type": "string", "description": "Password database."},
                "host": {"type": "string", "description": "Host database."},
                "port": {"type": "integer", "description": "Port database."},
            },
            "required": ["db_type", "table"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        db_type = str(kwargs.get("db_type", "")).strip().lower()
        table = str(kwargs.get("table") or "").strip()
        if not table:
            return "Error: parameter 'table' wajib diisi."
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$.]*", table):
            return (f"Error: nama tabel '{table}' tidak valid. Hanya huruf, angka, dan garis "
                    f"bawah yang diterima (nama tabel tidak bisa di-parameter-kan di SQL).")

        db_type = _normalize_kind(db_type)
        if db_type == "sqlite":
            abs_path, err = DatabaseQueryTool.find_sqlite_file(workspace_path, kwargs.get("db_name"))
            if not abs_path:
                return err
            try:
                conn = _sqlite_connect(abs_path, timeout=15)
            except Exception as e:
                return f"Error SQLite: {e}"
            quote = '"'
        elif db_type in ("postgres", "mysql"):
            target, err = resolve_project_db(workspace_path, db_type, kwargs)
            if not target:
                return err
            # `db_lain.tabel` di MySQL = database lain.
            if db_type == "mysql" and "." in table and table.split(".")[0] != target.db_name:
                return (f"Ditolak: '{table}' merujuk database lain. Agent hanya boleh membaca "
                        f"database proyek '{target.db_name}'.")
            connect = _pg_connect if db_type == "postgres" else _mysql_connect
            conn = connect(target.host, target.port, target.db_name, target.user, target.password)
            if conn is None:
                driver = "psycopg[binary]" if db_type == "postgres" else "pymysql"
                return f"Error: db_profile untuk {db_type} butuh driver Python (`pip install {driver}`)."
            quote = '"' if db_type == "postgres" else "`"
        else:
            return f"Error: db_profile belum mendukung '{db_type}'. Pakai sqlite, postgres, atau mysql."

        try:
            return self._profile(conn, table, quote)
        except Exception as e:
            return f"Error saat memprofilkan '{table}': {type(e).__name__}: {e}"
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _secret_shapes(cur, conn, cq: str, tq: str, sample: int = 500) -> str:
        try:
            cur.execute(f"SELECT {cq} FROM {tq} WHERE {cq} IS NOT NULL LIMIT {sample}")
            shapes: Dict[str, int] = {}
            for (value,) in cur.fetchall():
                shape = re.sub(r" \d+ char$", "", secret_shape(value))
                shapes[shape] = shapes.get(shape, 0) + 1
        except Exception:
            _rollback(conn)
            return "isi disembunyikan"
        if not shapes:
            return "isi disembunyikan"
        text = "bentuk: " + ", ".join(f"{k}={n}" for k, n in sorted(shapes.items(), key=lambda kv: -kv[1]))
        if "POLOS" in shapes:
            text += "  [⚠ ada nilai yang tampak belum di-hash]"
        return text

    @staticmethod
    def _profile(conn, table: str, q: str) -> str:
        cur = conn.cursor()
        # Tiap bagian dikutip sendiri: "billing.invoices" utuh dibaca Postgres sebagai
        # satu nama tabel bertitik, bukan tabel invoices di schema billing.
        tq = ".".join(f"{q}{part}{q}" for part in table.split("."))
        # Postgres tidak punya MIN/MAX untuk boolean, json, uuid lama, dsb. Bandingkan
        # dalam bentuk teks sebagai cadangan — urutannya leksikal, tapi NULL%, jumlah
        # unik, dan sebaran nilainya tetap benar.
        text_type = "CHAR" if q == "`" else "TEXT"
        cur.execute(f"SELECT * FROM {tq} LIMIT 1")
        columns = [d[0] for d in cur.description]

        cur.execute(f"SELECT COUNT(*) FROM {tq}")
        total = cur.fetchone()[0]
        if not total:
            return f"=== Profil {table} ===\nTabel kosong (0 baris)."

        lines = [f"=== Profil {table} ===", f"{total} baris, {len(columns)} kolom", ""]
        for col in columns:
            cq = f"{q}{col}{q}"
            stats = None
            for expr in (cq, f"CAST({cq} AS {text_type})"):
                try:
                    cur.execute(
                        f"SELECT COUNT(*) - COUNT({cq}), COUNT(DISTINCT {expr}), "
                        f"MIN({expr}), MAX({expr}) FROM {tq}"
                    )
                    stats = cur.fetchone()
                    cq = expr
                    break
                except Exception as e:
                    # Di Postgres satu query gagal membatalkan seluruh transaksi: tanpa
                    # rollback, SEMUA kolom sesudahnya ikut gagal "transaction is aborted".
                    _rollback(conn)
                    err = e
            if stats is None:
                lines.append(f"{col}: (gagal diprofilkan: {str(err).strip().splitlines()[0]})")
                continue
            nulls, distinct, vmin, vmax = stats

            null_pct = (nulls or 0) / total * 100
            parts = [f"unik {distinct}", f"NULL {null_pct:.0f}%"]
            if is_sensitive_column(col):
                # Rentang & nilai tersering membocorkan isinya; sebaran bentuknya
                # (bcrypt vs teks polos) yang menjawab "apakah datanya benar".
                lines.append(f"{col}: " + ", ".join(parts) + ", "
                             + DatabaseProfileTool._secret_shapes(cur, conn, cq, tq))
                continue
            if vmin is not None and str(vmin) != str(vmax):
                parts.append(f"rentang {str(vmin)[:30]} … {str(vmax)[:30]}")
            elif vmin is not None:
                parts.append(f"selalu {str(vmin)[:40]}")

            flags = []
            if null_pct >= 90:
                flags.append("⚠ hampir seluruhnya NULL")
            if distinct == 1 and total > 1:
                flags.append("⚠ hanya satu nilai — kolom ini tidak membedakan apa pun")
            if distinct == total and total > 5:
                flags.append("kandidat kunci unik")

            line = f"{col}: " + ", ".join(parts)
            if flags:
                line += "  [" + "; ".join(flags) + "]"
            lines.append(line)

            # Sebaran nilai hanya berarti untuk kolom kategorikal — pada kolom yang
            # semua nilainya unik, "tersering" hanya daftar acak bernilai 1.
            if 1 < (distinct or 0) <= 20 and distinct < total:
                try:
                    cur.execute(
                        f"SELECT {cq}, COUNT(*) c FROM {tq} "
                        f"GROUP BY {cq} ORDER BY c DESC LIMIT 5"
                    )
                    top = ", ".join(f"{str(v)[:20]}={n}" for v, n in cur.fetchall())
                    lines.append(f"    tersering: {top}")
                except Exception:
                    _rollback(conn)

        return truncate_output("\n".join(lines))
