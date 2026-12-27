"""DB-API compatibility for libsql-py 1.0.0; no local replica or cached reads."""
import os
import sqlite3
from app.services.cloud_config import validate


class Row:
    def __init__(self, names, values):
        self.names, self.values = names, values
    def keys(self):
        return self.names
    def __getitem__(self, key):
        return self.values[key] if isinstance(key, (int, slice)) else self.values[self.names.index(key)]
    def __iter__(self):
        return iter(self.values)
    def __len__(self):
        return len(self.values)


def invoke(fn, *args):
    import libsql
    try:
        return fn(*args)
    except libsql.IntegrityError:
        raise sqlite3.IntegrityError("Database constraint violation") from None
    except libsql.Error:
        # No remote SQL, connection URL, credential or error body in logs/responses.
        raise sqlite3.OperationalError("Remote storage unavailable") from None


class Cursor:
    def __init__(self, raw):
        self.raw = raw
    def execute(self, sql, params=()):
        invoke(self.raw.execute, sql, params)
        return self
    @property
    def lastrowid(self):
        return self.raw.lastrowid
    @property
    def rowcount(self):
        return self.raw.rowcount
    def _row(self, values):
        return None if values is None else Row(tuple(c[0] for c in self.raw.description), values)
    def fetchone(self):
        return self._row(invoke(self.raw.fetchone))
    def fetchall(self):
        return [self._row(v) for v in invoke(self.raw.fetchall)]
    def fetchmany(self, size):
        return [self._row(v) for v in invoke(self.raw.fetchmany, size)]
    def __iter__(self):
        while (row := self.fetchone()) is not None:
            yield row


class Connection:
    def __init__(self, raw):
        self.raw = raw
    def cursor(self):
        return Cursor(invoke(self.raw.cursor))
    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)
    def commit(self):
        invoke(self.raw.commit)
    def rollback(self):
        invoke(self.raw.rollback)
    def close(self):
        invoke(self.raw.close)


def connect():
    validate()
    import libsql
    conn = Connection(invoke(lambda: libsql.connect(os.environ["TURSO_DATABASE_URL"],
                 auth_token=os.environ["TURSO_AUTH_TOKEN"], timeout=5.0)))
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise sqlite3.OperationalError("Foreign key enforcement unavailable")
        return conn
    except Exception:
        conn.close()
        raise
