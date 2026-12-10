"""Small DB-API bridge for existing parameterized read and profile queries."""

import re
from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass

PARAMETER = re.compile(r"(?<!:):([a-z_][a-z_0-9]*)")
INTEGER_PARAMETERS = {"notification_id", "require_known_effective", "review_only"}
NAMESPACES = {"cc_catalog", "cc_personal", "cc_career", "cc_security"}


class Row:
    """Preserve the numeric, named and dictionary access used by sqlite3.Row callers."""

    def __init__(self, columns):
        self.columns = columns
        self.values = tuple(columns.values())

    def keys(self):
        return self.columns.keys()

    def __getitem__(self, key):
        return self.values[key] if isinstance(key, (int, slice)) else self.columns[key]

    def __iter__(self):
        return iter(self.values)


class QueryResult:
    """Wrap driver rows without changing business logic."""

    def __init__(self, cursor):
        self.cursor = cursor

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def fetchone(self):
        row = self.cursor.fetchone()
        return Row(row) if row is not None else None

    def fetchall(self):
        return [Row(row) for row in self.cursor.fetchall()]

    def __iter__(self):
        return (Row(row) for row in self.cursor)


class Connection:
    """Execute trusted SQL text with translated placeholders and bound values."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, statement, values=None):
        if values is not None:
            if isinstance(values, Mapping):
                statement = PARAMETER.sub(lambda match: f'%({match[1]})s::'
                                          f'{"bigint" if match[1] in INTEGER_PARAMETERS else "text"}', statement)
            else:
                statement = statement.replace("?", "%s")
        return QueryResult(self.raw.execute(statement, values))

    def executemany(self, statement, rows):
        with self.raw.cursor() as cursor:
            cursor.executemany(statement.replace("?", "%s"), rows)

    def close(self):
        self.raw.close()


def connect(dsn, namespace, *, read_only=False):
    """Connect with a fixed namespace. The driver is optional in the SQLite app."""
    import psycopg
    from psycopg.rows import dict_row

    if namespace not in NAMESPACES:
        raise ValueError("Invalid database namespace.")
    db = psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=5)
    try:
        db.execute(f"SET search_path TO {namespace},cc_catalog,pg_catalog")
        db.execute("SET statement_timeout TO '12s'")
        if read_only:
            db.execute("SET default_transaction_read_only TO on")
            db.execute("SET default_transaction_isolation TO 'repeatable read'")
    except BaseException:
        db.close()
        raise
    return Connection(db)


@dataclass(frozen=True, repr=False)
class PostgresCatalog:
    """Explicit application-supplied descriptor for a read-only reviewed catalog."""

    dsn: str

    def open(self):
        return connect(self.dsn, "cc_catalog", read_only=True)


@contextmanager
def source_lease(dsn, source_key):
    """Keep one PostgreSQL connection open for the duration of a shared source run.

    Closing this dedicated connection releases the advisory lock even on failure.
    Workers must all acquire the same source key before collecting.
    """
    with closing(connect(dsn, "cc_career")) as db:
        acquired = db.execute("SELECT pg_try_advisory_lock(hashtextextended(?,260026))",
                              (source_key,)).fetchone()[0]
        yield acquired
