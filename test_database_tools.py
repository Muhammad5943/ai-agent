"""
Uji tool database (db_profile, db_schema, db_query) pada perilaku khas Postgres.

Regresi nyata (24 Okt 2026, ajbot_dbtest):
- db_profile: MIN(boolean) gagal di Postgres, lalu SEMUA kolom sesudahnya ikut gagal
  "current transaction is aborted" karena tidak ada rollback.
- db_profile: 'billing.invoices' dikutip utuh jadi "billing.invoices" — tabel tak ditemukan.
- db_schema: hanya schema public, FK tanpa tabel tujuan, tanpa indeks/jumlah baris.
- db_query: menolak DATABASE_URL tanpa password (trust auth / .pgpass) sebelum mencoba.

Tes live memakai database scratch `ajbot_dbtest`; set AJBOT_TEST_PG_URL ke URL-nya
(mis. postgres://postgres:...@localhost:5432/ajbot_dbtest) untuk menjalankannya.
"""

import os
import shutil
import tempfile

import pytest

import tools.database_tools as dbt
from tools.database_tools import DatabaseProfileTool, DatabaseQueryTool, GetDatabaseSchemaTool


class _PgLikeConn:
    """Koneksi tiruan dengan aturan transaksi Postgres: satu error membatalkan semuanya."""

    def __init__(self):
        self.aborted = False
        self.sql = []

    def cursor(self):
        return _PgLikeCursor(self)

    def rollback(self):
        self.aborted = False

    def close(self):
        pass


class _PgLikeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.sql.append(sql)
        if self.conn.aborted:
            raise Exception("current transaction is aborted, commands ignored until end of transaction block")
        if 'MIN("flag")' in sql:
            self.conn.aborted = True
            raise Exception("function min(boolean) does not exist")
        if "LIMIT 1" in sql:
            self.description = [("id",), ("flag",), ("name",)]
            self._rows = [(1, True, "a")]
        elif sql.startswith("SELECT COUNT(*) FROM"):
            self._rows = [(3,)]
        elif "GROUP BY" in sql:
            self._rows = [("true", 2), ("false", 1)]
        else:
            self._rows = [(0, 2 if "flag" in sql else 3, "false" if "flag" in sql else 1,
                           "true" if "flag" in sql else 3)]

    def fetchone(self):
        return self._rows[0]

    def fetchall(self):
        return self._rows


def test_profile_kolom_boolean_tidak_menggagalkan_kolom_sesudahnya():
    conn = _PgLikeConn()
    out = DatabaseProfileTool._profile(conn, "customers", '"')
    assert "gagal diprofilkan" not in out
    assert "flag: unik 2" in out and "tersering: true=2" in out
    assert "name: unik 3" in out  # kolom SESUDAH boolean tetap diprofilkan
    assert any('CAST("flag" AS TEXT)' in s for s in conn.sql)


def test_profile_tabel_bertitik_dikutip_per_bagian():
    conn = _PgLikeConn()
    DatabaseProfileTool._profile(conn, "billing.invoices", '"')
    assert conn.sql[0] == 'SELECT * FROM "billing"."invoices" LIMIT 1'


def test_profile_tidak_menampilkan_tersering_untuk_kolom_yang_semuanya_unik():
    conn = _PgLikeConn()
    out = DatabaseProfileTool._profile(conn, "customers", '"')
    id_line = next(i for i, ln in enumerate(out.splitlines()) if ln.startswith("id:"))
    assert "tersering" not in out.splitlines()[id_line + 1]


@pytest.fixture
def pg_ws_tanpa_password():
    path = tempfile.mkdtemp(prefix="ajbot_db_")
    with open(os.path.join(path, ".env"), "w") as f:
        f.write("DATABASE_URL=postgres://postgres@localhost:5432/appdb\n")
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_url_tanpa_password_tetap_dicoba_konek(pg_ws_tanpa_password, monkeypatch):
    calls = []

    def fake_connect(host, port, db_name, user, password):
        calls.append((user, password))
        raise Exception('FATAL:  password authentication failed for user "postgres"')

    monkeypatch.setattr(dbt, "_pg_connect", fake_connect)
    out = DatabaseQueryTool().execute(pg_ws_tanpa_password, db_type="postgres", query="SELECT 1")
    assert calls == [("postgres", None)]
    assert out.startswith("⚠️ OTENTIKASI DIBUTUHKAN") and "password authentication failed" in out


# ------------------------------------------------------------------ live Postgres

PG_URL = os.getenv("AJBOT_TEST_PG_URL")
live = pytest.mark.skipif(not PG_URL, reason="set AJBOT_TEST_PG_URL ke database ajbot_dbtest")


@pytest.fixture
def live_ws():
    path = tempfile.mkdtemp(prefix="ajbot_db_live_")
    with open(os.path.join(path, ".env"), "w") as f:
        f.write(f"DATABASE_URL={PG_URL}\n")
    dbt._schema_cache.clear()
    yield path
    shutil.rmtree(path, ignore_errors=True)


@live
def test_live_schema_memuat_relasi_indeks_dan_schema_lain(live_ws):
    out = GetDatabaseSchemaTool().execute(live_ws, db_type="postgres")
    assert "customer_id integer NOT NULL → customers.id" in out
    assert "billing.invoices (10 baris)" in out and "order_id integer → Orders.id" in out
    assert "email character varying(120) UNIQUE NOT NULL" in out
    assert "index: Orders_pkey UNIQUE, idx_orders_customer" in out
    assert "active_customers (? baris) [view]" in out


@live
def test_live_profile_boolean_jsonb_array(live_ws):
    out = DatabaseProfileTool().execute(live_ws, db_type="postgres", table="customers")
    assert "gagal diprofilkan" not in out
    assert "is_active: unik 2" in out and "meta: unik 2" in out and "tags: unik 1" in out


@live
def test_live_query_tetap_read_only(live_ws):
    q = DatabaseQueryTool()
    assert q.execute(live_ws, db_type="postgres",
                     query="WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d").startswith("Ditolak")
    out = q.execute(live_ws, db_type="postgres", query="SELECT count(*) FROM customers")
    assert "30" in out


# ------------------------------------------------------------ kolom rahasia

def test_kolom_rahasia_disamarkan_tapi_bentuknya_terlihat():
    out = dbt._format_rows(["id", "password", "api_key"],
                           [(1, "rahasia", "$2b$10$" + "a" * 53)], "t")
    assert "rahasia |" not in out and "aaaa" not in out
    assert "<rahasia: POLOS 7 char>" in out and "<rahasia: bcrypt>" in out


def test_deteksi_kolom_rahasia_per_kata():
    for name in ("password", "passwordHash", "reset_token", "apiKey", "client_secret", "card_number"):
        assert dbt.is_sensitive_column(name), name
    for name in ("passport_no", "compass", "tokens_used", "is_pinned", "passenger"):
        assert not dbt.is_sensitive_column(name), name
