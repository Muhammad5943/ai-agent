"""
Tools untuk analisis dan interaksi database (SQL & NoSQL).
Mendukung SQLite, PostgreSQL, MySQL, MongoDB, dan Redis.
Menerapkan sistem kredensial interaktif bila otentikasi dibutuhkan.
"""

import os
import json
import sqlite3
import subprocess
from typing import Dict, Any, List, Optional
from tools.base import BaseTool, truncate_output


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


class DatabaseQueryTool(BaseTool):
    """Tool untuk menjalankan kueri/perintah ke database SQL atau NoSQL."""

    @property
    def name(self) -> str:
        return "db_query"

    @property
    def description(self) -> str:
        return (
            "Menjalankan query/perintah ke database (SQLite, PostgreSQL, MySQL, MongoDB, atau Redis). "
            "Gunakan untuk memeriksa isi data fisik. Jika kredensial (user/password) dibutuhkan tapi belum "
            "diberikan, tool ini akan meminta Anda bertanya langsung kepada user."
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
                "query": {
                    "type": "string",
                    "description": "Perintah query SQL atau NoSQL (mis. 'SELECT * FROM users LIMIT 5;', 'db.users.find().limit(5)', 'KEYS *').",
                },
                "db_name": {
                    "type": "string",
                    "description": "Nama file database SQLite atau nama database Postgres/MySQL/MongoDB.",
                },
                "user": {
                    "type": "string",
                    "description": "Username database (opsional jika ada di .env).",
                },
                "password": {
                    "type": "string",
                    "description": "Password database (opsional jika ada di .env).",
                },
                "host": {
                    "type": "string",
                    "description": "Host database (default: localhost).",
                },
                "port": {
                    "type": "integer",
                    "description": "Port database (opsional, default menyesuaikan db_type).",
                },
            },
            "required": ["db_type", "query"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        db_type = str(kwargs.get("db_type", "")).strip().lower()
        query = str(kwargs.get("query", "")).strip()
        db_name = kwargs.get("db_name")
        user = kwargs.get("user") or _try_env_or_config(workspace_path, ["DB_USER", "DB_USERNAME", "POSTGRES_USER", "MYSQL_USER", "MONGO_INITDB_ROOT_USERNAME"])
        password = kwargs.get("password") or _try_env_or_config(workspace_path, ["DB_PASSWORD", "DB_PASS", "POSTGRES_PASSWORD", "MYSQL_PASSWORD", "REDIS_PASSWORD", "MONGO_INITDB_ROOT_PASSWORD"])
        host = kwargs.get("host") or _try_env_or_config(workspace_path, ["DB_HOST", "POSTGRES_HOST", "MYSQL_HOST", "REDIS_HOST", "MONGO_HOST"]) or "localhost"
        port = kwargs.get("port")

        if not query:
            return "Error: Parameter 'query' wajib diisi."

        if db_type == "sqlite":
            return self._query_sqlite(workspace_path, db_name, query)
        elif db_type in ("postgres", "postgresql"):
            return self._query_postgres(host, port or 5432, db_name, user, password, query)
        elif db_type == "mysql":
            return self._query_mysql(host, port or 3306, db_name, user, password, query)
        elif db_type in ("mongo", "mongodb"):
            return self._query_mongo(host, port or 27017, db_name, user, password, query)
        elif db_type == "redis":
            return self._query_redis(host, port or 6379, password, query)
        else:
            return f"Error: Tipe database '{db_type}' tidak didukung. Pilihan valid: sqlite, postgres, mysql, mongodb, redis."

    def _query_sqlite(self, workspace_path: str, db_name: Optional[str], query: str) -> str:
        if not db_name:
            # Cari file .db / .sqlite di workspace
            candidates = []
            for root, _, files in os.walk(workspace_path):
                if any(x in root for x in (".git", "node_modules", ".venv")):
                    continue
                for f in files:
                    if f.endswith((".db", ".sqlite", ".sqlite3")):
                        candidates.append(os.path.join(root, f))
            if not candidates:
                return "Error: Tidak menemukan file SQLite (.db / .sqlite). Harap tentukan 'db_name' (path file SQLite)."
            db_name = candidates[0]

        abs_path = os.path.abspath(os.path.expanduser(db_name)) if os.path.isabs(db_name) else os.path.join(workspace_path, db_name)
        if not os.path.isfile(abs_path):
            return f"Error: File database SQLite '{abs_path}' tidak ditemukan."

        try:
            conn = sqlite3.connect(abs_path)
            cursor = conn.cursor()
            cursor.execute(query)
            if query.lstrip().lower().startswith(("select", "pragma", "explain")):
                rows = cursor.fetchmany(50)
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                conn.close()
                return f"=== Hasil Query SQLite ({abs_path}) ===\nKolom: {columns}\nJumlah Baris (max 50): {len(rows)}\nData:\n" + json.dumps(rows, indent=2, default=str)
            else:
                conn.commit()
                affected = cursor.rowcount
                conn.close()
                return f"OK: Query berhasil dieksekusi ({affected} baris terpengaruh)."
        except Exception as e:
            return f"Error SQLite: {e}"

    def _query_postgres(self, host: str, port: int, db_name: Optional[str], user: Optional[str], password: Optional[str], query: str) -> str:
        if not user or not password:
            return (
                "⚠️ OTENTIKASI DIBUTUHKAN: Kredensial PostgreSQL (User & Password) belum lengkap/ditemukan. "
                "Harap BERHENTI dan TANYAKAN KREDENSIAL (User dan Password) kepada user di chat sebelum memanggil tool ini lagi."
            )
        db_name = db_name or "postgres"

        # Coba psql CLI
        env = os.environ.copy()
        env["PGPASSWORD"] = password
        cmd = ["psql", "-h", host, "-p", str(port), "-U", user, "-d", db_name, "-c", query]
        try:
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return f"=== Hasil Query PostgreSQL ({db_name}) ===\n" + res.stdout
            return f"Error PostgreSQL (psql): {res.stderr}"
        except FileNotFoundError:
            return f"Error: CLI 'psql' tidak terpasang di sistem. Pasang psql atau pastikan driver PostgreSQL tersedia."
        except Exception as e:
            return f"Error PostgreSQL: {e}"

    def _query_mysql(self, host: str, port: int, db_name: Optional[str], user: Optional[str], password: Optional[str], query: str) -> str:
        if not user or not password:
            return (
                "⚠️ OTENTIKASI DIBUTUHKAN: Kredensial MySQL (User & Password) belum lengkap/ditemukan. "
                "Harap BERHENTI dan TANYAKAN KREDENSIAL (User dan Password) kepada user di chat sebelum memanggil tool ini lagi."
            )
        db_name = db_name or ""

        cmd = ["mysql", "-h", host, "-P", str(port), "-u", user, f"-p{password}", "-e", query]
        if db_name:
            cmd.append(db_name)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return f"=== Hasil Query MySQL ({db_name or 'server'}) ===\n" + res.stdout
            return f"Error MySQL: {res.stderr}"
        except FileNotFoundError:
            return f"Error: CLI 'mysql' tidak terpasang di sistem."
        except Exception as e:
            return f"Error MySQL: {e}"

    def _query_mongo(self, host: str, port: int, db_name: Optional[str], user: Optional[str], password: Optional[str], query: str) -> str:
        db_name = db_name or "test"
        uri_auth = f"{user}:{password}@" if (user and password) else ""
        uri = f"mongodb://{uri_auth}{host}:{port}/{db_name}"

        cmd = ["mongosh", uri, "--eval", query]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return f"=== Hasil Query MongoDB ({db_name}) ===\n" + res.stdout
            return f"Error MongoDB (mongosh): {res.stderr}"
        except FileNotFoundError:
            return "Error: CLI 'mongosh' / 'mongo' tidak terpasang di sistem."
        except Exception as e:
            return f"Error MongoDB: {e}"

    def _query_redis(self, host: str, port: int, password: Optional[str], query: str) -> str:
        cmd = ["redis-cli", "-h", host, "-p", str(port)]
        if password:
            cmd.extend(["-a", password])
        cmd.extend(query.split())

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if res.returncode == 0:
                return f"=== Hasil Query Redis ===\n" + res.stdout
            return f"Error Redis: {res.stderr}"
        except FileNotFoundError:
            return "Error: CLI 'redis-cli' tidak terpasang di sistem."
        except Exception as e:
            return f"Error Redis: {e}"


class GetDatabaseSchemaTool(BaseTool):
    """Tool untuk memetakan skema (tabel, kolom, indeks, koleksi) database."""

    @property
    def name(self) -> str:
        return "db_schema"

    @property
    def description(self) -> str:
        return (
            "Memetakan skema struktur database (daftar tabel/koleksi, kolom, tipe data, dan foreign key). "
            "Gunakan ini untuk memahami hubungan antar-tabel sebelum menulis kueri atau mengubah kode ORM."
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
                "db_name": {
                    "type": "string",
                    "description": "Nama file database SQLite atau nama database Postgres/MySQL/MongoDB.",
                },
                "user": {"type": "string", "description": "Username database."},
                "password": {"type": "string", "description": "Password database."},
                "host": {"type": "string", "description": "Host database."},
            },
            "required": ["db_type"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        db_type = str(kwargs.get("db_type", "")).strip().lower()

        if db_type == "sqlite":
            query = "SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'index') AND name NOT LIKE 'sqlite_%';"
            tool = DatabaseQueryTool()
            return tool.execute(workspace_path, db_type="sqlite", query=query, db_name=kwargs.get("db_name"))
        elif db_type in ("postgres", "postgresql"):
            query = (
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position;"
            )
            tool = DatabaseQueryTool()
            return tool.execute(workspace_path, db_type="postgres", query=query, **kwargs)
        elif db_type == "mysql":
            query = "SHOW TABLES; SHOW FULL COLUMNS FROM " + (kwargs.get("db_name") or "information_schema");
            tool = DatabaseQueryTool()
            return tool.execute(workspace_path, db_type="mysql", query="SHOW TABLES;", **kwargs)
        elif db_type in ("mongo", "mongodb"):
            tool = DatabaseQueryTool()
            return tool.execute(workspace_path, db_type="mongodb", query="db.getCollectionNames()", **kwargs)
        elif db_type == "redis":
            tool = DatabaseQueryTool()
            return tool.execute(workspace_path, db_type="redis", query="INFO keyspace", **kwargs)
        else:
            return f"Error: Tipe database '{db_type}' tidak dikenal."
