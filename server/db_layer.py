"""Small SQLite/PostgreSQL compatibility layer for the app's existing SQL.

Set DATABASE_URL to a Neon PostgreSQL URL to use durable PostgreSQL.
Without it, local development continues to use SQLite.
"""
import os
import re
import sqlite3 as _sqlite3

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
Row = _sqlite3.Row


class _Cursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)

    @property
    def description(self):
        return self._cursor.description


class _PGConnection:
    def __init__(self, url):
        import psycopg
        from psycopg.rows import dict_row
        self._conn = psycopg.connect(url, row_factory=dict_row, connect_timeout=15)
        self.row_factory = None

    def execute(self, query, params=()):
        sql = str(query).strip()
        upper = sql.upper()
        if upper.startswith("PRAGMA TABLE_INFO("):
            table = re.findall(r"PRAGMA\\s+table_info\\(([^)]+)\\)", sql, re.I)[0].strip().strip('"')
            cur = self._conn.execute(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position",
                (table,))
            return _Cursor(cur)
        sql = re.sub(r"^BEGIN\\s+IMMEDIATE$", "BEGIN", sql, flags=re.I)
        sql = re.sub(r"INSERT\\s+OR\\s+IGNORE\\s+INTO", "INSERT INTO", sql, flags=re.I)
        if upper.startswith("INSERT OR IGNORE"):
            sql += " ON CONFLICT DO NOTHING"
        sql = re.sub(r"INTEGER\\s+PRIMARY\\s+KEY\\s+AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", sql, flags=re.I)
        sql = re.sub(r"\\bBLOB\\b", "BYTEA", sql, flags=re.I)
        wants_id = bool(re.match(r"INSERT\\s+INTO\\s+positions\\b", sql, re.I)) and "RETURNING" not in sql.upper()
        if wants_id:
            sql += " RETURNING id"
        sql = sql.replace("?", "%s")
        cur = self._conn.execute(sql, tuple(params or ()))
        lastrowid = None
        if wants_id:
            row = cur.fetchone()
            lastrowid = row["id"] if row else None
        return _Cursor(cur, lastrowid)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()
        return False


class _SQLiteConnection:
    def __init__(self, path, timeout=30):
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._conn = _sqlite3.connect(path, timeout=timeout)
        self._conn.row_factory = _sqlite3.Row
        self.row_factory = _sqlite3.Row

    def execute(self, query, params=()):
        return self._conn.execute(query, params or ())

    def commit(self): self._conn.commit()
    def close(self): self._conn.close()
    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None: self._conn.commit()
            else: self._conn.rollback()
        finally: self._conn.close()
        return False


def connect(database="radar.db", timeout=30):
    if DATABASE_URL:
        return _PGConnection(DATABASE_URL)
    return _SQLiteConnection(database, timeout)
