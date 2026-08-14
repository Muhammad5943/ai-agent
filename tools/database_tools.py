"""
Tools untuk analisis dan interaksi database (SQL & NoSQL).
Mendukung SQLite, PostgreSQL, MySQL, MongoDB, dan Redis.

Tiga hal yang menentukan bentuk modul ini:

1. **Query tulis harus bisa dibedakan dari query baca SEBELUM dijalankan.** Lapisan izin
   di CLI hanya menerima nama tool dan argumennya, jadi klasifikasinya (`classify_sql`)
   harus berupa fungsi murni yang bisa dipanggil dari luar. Tanpa itu `DROP TABLE`
   lewat begitu saja seperti `SELECT`.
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
from typing import Dict, Any, List, Optional, Tuple
from tools.base import BaseTool, truncate_output

# Query yang lebih lama dari ini otomatis dijelaskan dengan EXPLAIN — pada titik itu
# pertanyaan user hampir selalu berubah dari "apa isinya" menjadi "kenapa lambat".
SLOW_QUERY_SECONDS = 2.0

MAX_ROWS = 50


# --------------------------------------------------------------- klasifikasi

_READ_ONLY_STARTERS = (
    "select", "show", "explain", "describe", "desc", "pragma", "with",
    "values", "table", "analyze",
)

_DESTRUCTIVE = ("drop", "truncate", "alter", "grant", "revoke", "create user")


def _strip_sql_noise(query: str) -> str:
    """Membuang komentar dan spasi agar kata kunci pertama benar-benar yang pertama."""
    text = re.sub(r"/\*.*?\*/", " ", str(query or ""), flags=re.S)
    text = re.sub(r"--[^\n]*", " ", text)
    text = re.sub(r"^\s*(?:#[^\n]*\n)+", " ", text)
    return text.strip()


def classify_sql(query: str) -> Optional[str]:
    """
    Menentukan apakah sebuah query mengubah data. None berarti aman (baca saja).

    Mengembalikan alasan yang bisa langsung ditampilkan ke user saat meminta izin.
    Sengaja konservatif: apa pun yang tidak dikenali diperlakukan sebagai query tulis,
    karena salah menebak ke arah "aman" berarti data user hilang tanpa satu pun
    pertanyaan.
    """
    text = _strip_sql_noise(query)
    if not text:
        return None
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

    # 'WITH ... SELECT' aman; 'WITH ... DELETE' tidak.
    if first == "with":
        if re.search(r"\b(delete|update|insert)\b", low):
            return "CTE yang berujung pada perubahan data"
        return None

    if first in _READ_ONLY_STARTERS:
        return None
    return f"perintah '{first}' tidak dikenali sebagai query baca"


def is_destructive_sql(query: str) -> bool:
    """True untuk perintah yang tidak bisa dibatalkan — tetap dikonfirmasi di mode --yolo."""
    reason = classify_sql(query)
    if not reason:
        return False
    return "MENGHAPUS" in reason or "SELURUH" in reason


_MONGO_WRITE = ("insertone", "insertmany", "updateone", "updatemany", "deleteone",
                "deletemany", "drop", "remove", "replaceone", "findandmodify",
                "bulkwrite", "renamecollection", "createindex")

_REDIS_WRITE = ("set", "del", "flushall", "flushdb", "rename", "expire", "hset",
                "lpush", "rpush", "sadd", "zadd", "incr", "decr", "unlink", "persist")


def classify_nosql(db_type: str, query: str) -> Optional[str]:
    low = str(query or "").lower()
    if db_type in ("mongo", "mongodb"):
        for word in _MONGO_WRITE:
            if word in low:
                return f"operasi MongoDB '{word}' yang mengubah data"
        return None
    if db_type == "redis":
        first = low.strip().split()[0] if low.strip() else ""
        if first in _REDIS_WRITE:
            return f"perintah Redis '{first.upper()}' yang mengubah data"
        return None
    return None


def classify_db_call(db_type: str, query: str) -> Optional[str]:
    """Satu pintu untuk lapisan izin: alasan perlu konfirmasi, atau None."""
    kind = str(db_type or "").strip().lower()
    if kind in ("mongo", "mongodb", "redis"):
        return classify_nosql(kind, query)
    return classify_sql(query)


# ------------------------------------------------------------- kredensial

def _try_env_or_config(workspace_path: str, key_patterns: List[str]) -> Optional[str]:
    """Mencari kredensial di lingkungan OS atau file .env di workspace."""
    for key in key_patterns:
        val = os.environ.get(key)
        if val:
            return val

    env_path = os.path.join(workspace_path, ".env")
    if os.path.isfile(env_path):
        try:
            with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    for pattern in key_patterns:
                        if k.upper() == pattern.upper():
                            return v
        except Exception:
            pass
    return None


def _resolve_credentials(workspace_path: str, kwargs: dict) -> dict:
    return {
        "user": kwargs.get("user") or _try_env_or_config(workspace_path, [
            "DB_USER", "DB_USERNAME", "POSTGRES_USER", "MYSQL_USER",
            "MONGO_INITDB_ROOT_USERNAME"]),
        "password": kwargs.get("password") or _try_env_or_config(workspace_path, [
            "DB_PASSWORD", "DB_PASS", "POSTGRES_PASSWORD", "MYSQL_PASSWORD",
            "REDIS_PASSWORD", "MONGO_INITDB_ROOT_PASSWORD"]),
        "host": kwargs.get("host") or _try_env_or_config(workspace_path, [
            "DB_HOST", "POSTGRES_HOST", "MYSQL_HOST", "REDIS_HOST", "MONGO_HOST"]) or "localhost",
        "port": kwargs.get("port"),
        "db_name": kwargs.get("db_name") or _try_env_or_config(workspace_path, [
            "DB_NAME", "DB_DATABASE", "POSTGRES_DB", "MYSQL_DATABASE"]),
    }


# ------------------------------------------------------------- eksekusi SQL

def _format_rows(columns: List[str], rows: List[tuple], title: str) -> str:
    if not rows:
        return f"=== {title} ===\nKolom: {', '.join(columns) or '(tidak ada)'}\n(0 baris)"
    widths = [len(c) for c in columns]
    text_rows = []
    for row in rows:
        cells = ["NULL" if v is None else str(v) for v in row]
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
        return drv.connect(host=host, port=port, dbname=db_name or "postgres",
                           user=user, password=password, connect_timeout=10)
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
        return drv.connect(**kwargs)
    return None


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
            conn.commit()
            out = f"OK: query dieksekusi ({cursor.rowcount} baris terpengaruh)."
        elapsed = time.time() - started
        if elapsed > SLOW_QUERY_SECONDS:
            out += f"\n\n⏱ Query ini butuh {elapsed:.1f} detik." + _explain_hint(conn, query)
        return out
    finally:
        try:
            conn.close()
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
            "Menjalankan query/perintah ke database (SQLite, PostgreSQL, MySQL, MongoDB, atau Redis). "
            "Gunakan untuk memeriksa isi data fisik. Query yang MENGUBAH data (INSERT/UPDATE/DELETE/DROP) "
            "akan meminta konfirmasi user lebih dulu. Jika kredensial dibutuhkan tapi belum ada di .env, "
            "tool ini akan meminta Anda bertanya langsung kepada user."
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
        db_type = str(kwargs.get("db_type", "")).strip().lower()
        query = str(kwargs.get("query", "")).strip()
        if not query:
            return "Error: Parameter 'query' wajib diisi."

        creds = _resolve_credentials(workspace_path, kwargs)

        if db_type == "sqlite":
            return self._query_sqlite(workspace_path, creds["db_name"], query)
        if db_type in ("postgres", "postgresql"):
            return self._query_postgres(creds["host"], creds["port"] or 5432,
                                        creds["db_name"], creds["user"],
                                        creds["password"], query)
        if db_type == "mysql":
            return self._query_mysql(creds["host"], creds["port"] or 3306,
                                     creds["db_name"], creds["user"],
                                     creds["password"], query)
        if db_type in ("mongo", "mongodb"):
            return self._query_mongo(creds["host"], creds["port"] or 27017,
                                     creds["db_name"], creds["user"],
                                     creds["password"], query)
        if db_type == "redis":
            return self._query_redis(creds["host"], creds["port"] or 6379,
                                     creds["password"], query)
        return (
            f"Error: Tipe database '{db_type}' tidak didukung. "
            f"Pilihan valid: sqlite, postgres, mysql, mongodb, redis."
        )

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

        abs_path = (os.path.abspath(os.path.expanduser(db_name)) if os.path.isabs(db_name)
                    else os.path.join(workspace_path, db_name))
        if not os.path.isfile(abs_path):
            return None, f"Error: File database SQLite '{abs_path}' tidak ditemukan."
        return abs_path, ""

    def _query_sqlite(self, workspace_path: str, db_name: Optional[str], query: str) -> str:
        abs_path, err = self.find_sqlite_file(workspace_path, db_name)
        if not abs_path:
            return err
        try:
            conn = sqlite3.connect(abs_path, timeout=10)
            return _run_dbapi(conn, query, f"SQLite {os.path.basename(abs_path)}")
        except Exception as e:
            return f"Error SQLite: {e}"

    # ----------------------------------------------------------- postgres

    def _query_postgres(self, host, port, db_name, user, password, query: str) -> str:
        if not user or not password:
            return (
                "⚠️ OTENTIKASI DIBUTUHKAN: Kredensial PostgreSQL (User & Password) belum lengkap/ditemukan. "
                "Harap BERHENTI dan TANYAKAN KREDENSIAL (User dan Password) kepada user di chat "
                "sebelum memanggil tool ini lagi."
            )
        db_name = db_name or "postgres"

        try:
            conn = _pg_connect(host, port, db_name, user, password)
        except Exception as e:
            return f"Error PostgreSQL (driver): {e}"
        if conn is not None:
            try:
                return _run_dbapi(conn, query, f"PostgreSQL {db_name}")
            except Exception as e:
                return f"Error PostgreSQL: {e}"

        env = os.environ.copy()
        env["PGPASSWORD"] = password
        cmd = ["psql", "-h", str(host), "-p", str(port), "-U", user, "-d", db_name, "-c", query]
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
        if conn is not None:
            try:
                return _run_dbapi(conn, query, f"MySQL {db_name or 'server'}")
            except Exception as e:
                return f"Error MySQL: {e}"

        cmd = ["mysql", "-h", str(host), "-P", str(port), "-u", user, f"-p{password}", "-e", query]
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

    def _query_redis(self, host, port, password, query: str) -> str:
        cmd = ["redis-cli", "-h", str(host), "-p", str(port)]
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
        db_type = str(kwargs.get("db_type", "")).strip().lower()
        creds = _resolve_credentials(workspace_path, kwargs)
        cache_key = f"{db_type}|{creds['host']}|{creds['db_name']}"
        if cache_key in _schema_cache:
            return _schema_cache[cache_key] + "\n[dari cache sesi ini]"

        if db_type == "sqlite":
            out = self._sqlite_schema(workspace_path, creds["db_name"])
        elif db_type in ("postgres", "postgresql"):
            out = self._sql_schema_via_query(
                DatabaseQueryTool()._query_postgres,
                (creds["host"], creds["port"] or 5432, creds["db_name"] or "postgres",
                 creds["user"], creds["password"]),
                _PG_SCHEMA_QUERY,
            )
        elif db_type == "mysql":
            db = creds["db_name"]
            if not db:
                return "Error: 'db_name' wajib diisi untuk memetakan skema MySQL."
            out = self._sql_schema_via_query(
                DatabaseQueryTool()._query_mysql,
                (creds["host"], creds["port"] or 3306, db, creds["user"], creds["password"]),
                _MYSQL_SCHEMA_QUERY.format(db=db.replace("'", "''")),
            )
        elif db_type in ("mongo", "mongodb"):
            out = DatabaseQueryTool().execute(
                workspace_path, db_type="mongodb",
                query="db.getCollectionNames().map(c => c + ' (' + db[c].countDocuments() + ' dok)')",
                **kwargs)
        elif db_type == "redis":
            out = DatabaseQueryTool().execute(workspace_path, db_type="redis",
                                              query="INFO keyspace", **kwargs)
        else:
            return f"Error: Tipe database '{db_type}' tidak dikenal."

        if not out.startswith("Error") and not out.startswith("⚠️"):
            _schema_cache[cache_key] = out
        return out

    @staticmethod
    def _sql_schema_via_query(runner, params: tuple, query: str) -> str:
        return runner(*params, query)

    # ------------------------------------------------------------- sqlite

    def _sqlite_schema(self, workspace_path: str, db_name: Optional[str]) -> str:
        abs_path, err = DatabaseQueryTool.find_sqlite_file(workspace_path, db_name)
        if not abs_path:
            return err
        try:
            conn = sqlite3.connect(abs_path, timeout=10)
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

        creds = _resolve_credentials(workspace_path, kwargs)
        if db_type == "sqlite":
            abs_path, err = DatabaseQueryTool.find_sqlite_file(workspace_path, creds["db_name"])
            if not abs_path:
                return err
            try:
                conn = sqlite3.connect(abs_path, timeout=15)
            except Exception as e:
                return f"Error SQLite: {e}"
            quote = '"'
        elif db_type in ("postgres", "postgresql"):
            conn = _pg_connect(creds["host"], creds["port"] or 5432,
                               creds["db_name"], creds["user"], creds["password"])
            if conn is None:
                return ("Error: db_profile untuk PostgreSQL butuh driver Python "
                        "(`pip install psycopg[binary]`); CLI psql tidak cukup.")
            quote = '"'
        elif db_type == "mysql":
            conn = _mysql_connect(creds["host"], creds["port"] or 3306,
                                  creds["db_name"], creds["user"], creds["password"])
            if conn is None:
                return "Error: db_profile untuk MySQL butuh driver Python (`pip install pymysql`)."
            quote = "`"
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
    def _profile(conn, table: str, q: str) -> str:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {q}{table}{q} LIMIT 1")
        columns = [d[0] for d in cur.description]

        cur.execute(f"SELECT COUNT(*) FROM {q}{table}{q}")
        total = cur.fetchone()[0]
        if not total:
            return f"=== Profil {table} ===\nTabel kosong (0 baris)."

        lines = [f"=== Profil {table} ===", f"{total} baris, {len(columns)} kolom", ""]
        for col in columns:
            cq = f"{q}{col}{q}"
            try:
                cur.execute(
                    f"SELECT COUNT(*) - COUNT({cq}), COUNT(DISTINCT {cq}), "
                    f"MIN({cq}), MAX({cq}) FROM {q}{table}{q}"
                )
                nulls, distinct, vmin, vmax = cur.fetchone()
            except Exception as e:
                lines.append(f"{col}: (gagal diprofilkan: {e})")
                continue

            null_pct = (nulls or 0) / total * 100
            parts = [f"unik {distinct}", f"NULL {null_pct:.0f}%"]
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

            # Sebaran nilai hanya berarti untuk kolom kategorikal.
            if 1 < (distinct or 0) <= 20:
                try:
                    cur.execute(
                        f"SELECT {cq}, COUNT(*) c FROM {q}{table}{q} "
                        f"GROUP BY {cq} ORDER BY c DESC LIMIT 5"
                    )
                    top = ", ".join(f"{str(v)[:20]}={n}" for v, n in cur.fetchall())
                    lines.append(f"    tersering: {top}")
                except Exception:
                    pass

        return truncate_output("\n".join(lines))
