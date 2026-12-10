"""Migrate protected SQLite snapshots into a local PostgreSQL staging database."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEMAS = {"recruitment": "cc_catalog", "profiles": "cc_personal", "watchlist": "cc_career"}
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")
FICTIONAL_ACCOUNTS = {
    "10000000-0000-4000-8000-000000000001": (False, True),
    "10000000-0000-4000-8000-000000000002": (False, False),
    "10000000-0000-4000-8000-000000000003": (True, True),
}


def local_dsn(dsn):
    """Restrict the import tool to a private local Unix socket."""
    from psycopg.conninfo import conninfo_to_dict
    config = conninfo_to_dict(dsn)
    path = Path(config.get("host", ""))
    if (os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE")
            or not path.is_absolute() or not path.is_dir() or path.stat().st_mode & 0o077
            or {"hostaddr", "service", "password"} & set(config)
            or set(config) - {"host", "port", "dbname", "user"}):
        raise ValueError("Migration requires an explicit private local Unix socket and no external connection options.")
    return config


def ident(name):
    """Quote trusted schema identifiers before building database queries."""
    if not IDENTIFIER.fullmatch(name):
        raise ValueError("Unexpected snapshot table or column.")
    return f'"{name}"'


def initialise(db):
    """Apply numbered migrations transactionally with a lock shared by importers."""
    db.execute("SELECT pg_advisory_xact_lock(260001)")
    db.execute("CREATE SCHEMA IF NOT EXISTS cc_meta")
    db.execute("CREATE TABLE IF NOT EXISTS cc_meta.migrations(name text PRIMARY KEY, digest text NOT NULL)")
    for path in sorted(ROOT.glob("[0-9][0-9][0-9]_*.sql")):
        sql = path.read_text()
        digest = hashlib.sha256(sql.encode()).hexdigest()
        previous = db.execute("SELECT digest FROM cc_meta.migrations WHERE name=%s", (path.name,)).fetchone()
        if previous:
            if previous[0] != digest:
                raise ValueError("An applied migration changed. Add a new numbered migration.")
            continue
        db.execute(sql)
        db.execute("INSERT INTO cc_meta.migrations VALUES(%s,%s)", (path.name,digest))


def read_snapshot(path):
    """Open an immutable checkpoint copy and validate SQLite referential integrity."""
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        db.close()
        raise ValueError("The SQLite snapshot failed its integrity checks.")
    return db


def transfer(db, source, namespace):
    """Insert in snapshot dependency order, and verify every copied value."""
    report = {}
    tables = source.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")
    for (table,) in tables:
        if table == "local_sessions":
            continue  # Never migrate legacy browser credentials.
        qualified = ident(namespace) + "." + ident(table)
        columns = source.execute(f"PRAGMA table_info({ident(table)})").fetchall()
        fields = [column[1] for column in columns]
        column_sql = ",".join(ident(field) for field in fields)
        rows = source.execute(f"SELECT {column_sql} FROM {ident(table)}").fetchall()
        placeholders = ",".join(["%s"] * len(fields))
        with db.cursor() as cursor:
            cursor.executemany(f"INSERT INTO {qualified} ({column_sql}) VALUES ({placeholders}) ON CONFLICT DO NOTHING", rows)
        copied = db.execute(f"SELECT {column_sql} FROM {qualified}").fetchall()
        if sorted(rows, key=repr) != sorted(copied, key=repr):
            raise ValueError(f"Snapshot verification failed for {namespace}.{table}. Use a fresh target or the identical snapshot.")
        for field in (column[1] for column in columns if column[5] and column[2] == "INTEGER"):
            sequence = db.execute("SELECT pg_get_serial_sequence(%s,%s)", (qualified,field)).fetchone()[0]
            if sequence:
                maximum = db.execute(f"SELECT MAX({ident(field)}) FROM {qualified}").fetchone()[0]
                if maximum is not None:
                    # Never move an identity sequence backwards on re-import.
                    db.execute("SELECT setval(%s::regclass,GREATEST(%s,(SELECT COALESCE(pg_sequence_last_value(%s::regclass),1))))", (sequence, maximum, sequence))
        report[table] = len(rows)
    return report


def verify_fictional(path, kind):
    """Accept only the explicit fictional private ownership IDs used by the staging fixtures."""
    table, owner = ("user_profiles", "user_id") if kind == "profiles" else ("watchlists", "owner")
    with closing(read_snapshot(path)) as db:
        owners = {row[0] for row in db.execute(f"SELECT DISTINCT {owner} FROM {table}")}
        if not owners <= FICTIONAL_ACCOUNTS.keys():
            raise ValueError("Private imports require the provided fictional fixture snapshots.")


def migrate(dsn, snapshots):
    """Apply schema and transfer a complete snapshot in one PostgreSQL transaction."""
    import psycopg
    config = local_dsn(dsn)
    for kind in ("profiles", "watchlist"):
        if kind in snapshots:
            verify_fictional(snapshots[kind], kind)
    with psycopg.connect(**config, connect_timeout=5) as db:
        initialise(db)
        for key, flags in FICTIONAL_ACCOUNTS.items():
            db.execute("INSERT INTO cc_security.accounts(user_id,admin,career_access) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                       (key, *flags))
        report = {}
        for kind, namespace in SCHEMAS.items():
            if kind in snapshots:
                with closing(read_snapshot(snapshots[kind])) as source:
                    report[kind] = transfer(db, source, namespace)
        return report


def main():
    """Run the local import and print counts after validation succeeds."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True, help="Private local Unix socket connection string.")
    for name in SCHEMAS:
        parser.add_argument("--" + name, type=Path, required=name == "recruitment")
    args = parser.parse_args()
    paths = {name: getattr(args, name) for name in SCHEMAS if getattr(args, name)}
    print(json.dumps(migrate(args.dsn, paths), indent=2))


if __name__ == "__main__":
    main()
