"""SQLite storage for primary-source tables and their import metadata."""

from datetime import datetime, timezone

CHUNK = 2000


def ensure_meta(conn) -> None:
    """Create the source_imports and source_columns metadata tables."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS source_imports ("
        "dataset TEXT NOT NULL, year INTEGER NOT NULL, geo TEXT NOT NULL, "
        "table_name TEXT NOT NULL, rows INTEGER NOT NULL, source_url TEXT, "
        "imported_at TEXT NOT NULL, PRIMARY KEY (dataset, year, geo))"
    )
    # How many values each column of an imported table holds (a year can
    # lack a table that started later, leaving its columns empty).
    conn.execute(
        "CREATE TABLE IF NOT EXISTS source_columns ("
        "table_name TEXT NOT NULL, column_name TEXT NOT NULL, "
        "filled INTEGER NOT NULL, PRIMARY KEY (table_name, column_name))"
    )
    conn.commit()


def replace_table(conn, table: str, columns: list, rows: list) -> None:
    """
    Atomically replace `table`. `columns` is a list of (name, type) with the
    key column first; `type` is TEXT or NUMERIC (NUMERIC stores whole numbers
    compactly as integers). Rows are inserted in small transactions so the
    scraper's writes aren't blocked for long.
    """
    staging = f"{table}__new"
    conn.execute(f'DROP TABLE IF EXISTS "{staging}"')
    defs = [f'"{columns[0][0]}" TEXT PRIMARY KEY'] + [
        f'"{name}" {kind}' for name, kind in columns[1:]
    ]
    conn.execute(f'CREATE TABLE "{staging}" ({", ".join(defs)})')
    marks = ", ".join("?" for _ in columns)
    sql = f'INSERT INTO "{staging}" VALUES ({marks})'
    for i in range(0, len(rows), CHUNK):
        conn.executemany(sql, rows[i:i + CHUNK])
        conn.commit()
    conn.execute("BEGIN")
    conn.execute(f'DROP TABLE IF EXISTS "{table}"')
    conn.execute(f'ALTER TABLE "{staging}" RENAME TO "{table}"')
    conn.commit()


def record_import(conn, dataset, year, geo, table, rows, url) -> None:
    """Upsert the source_imports row for one imported table."""
    ensure_meta(conn)
    conn.execute(
        "INSERT INTO source_imports VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(dataset, year, geo) DO UPDATE SET "
        "table_name = excluded.table_name, rows = excluded.rows, "
        "source_url = excluded.source_url, "
        "imported_at = excluded.imported_at",
        (dataset, year, geo, table, rows, url,
         datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    record_columns(conn, table)


def record_columns(conn, table: str) -> None:
    """Store how many values each column of an imported table holds."""
    ensure_meta(conn)
    columns = table_columns(conn, table)
    counts = conn.execute(
        "SELECT " + ", ".join(f'COUNT("{c}")' for c in columns)
        + f' FROM "{table}"').fetchone()
    conn.execute("DELETE FROM source_columns WHERE table_name = ?", (table,))
    conn.executemany("INSERT INTO source_columns VALUES (?, ?, ?)",
                     [(table, c, n) for c, n in zip(columns, counts)])
    conn.commit()


def filled_columns(conn, table: str):
    """Columns of an imported table holding any value; None if unknown."""
    ensure_meta(conn)
    rows = conn.execute(
        "SELECT column_name, filled FROM source_columns "
        "WHERE table_name = ?", (table,)).fetchall()
    return {c for c, n in rows if n} if rows else None


def backfill_columns(conn) -> list:
    """record_columns() for imported tables that predate it. -> tables."""
    ensure_meta(conn)
    missing = [r[0] for r in conn.execute(
        "SELECT DISTINCT table_name FROM source_imports WHERE table_name "
        "NOT IN (SELECT table_name FROM source_columns) ORDER BY 1")]
    for table in missing:
        record_columns(conn, table)
    return missing


def imports(conn, read_only: bool = False) -> list:
    """All source_imports rows as dicts, oldest dataset/year first."""
    if not read_only:
        ensure_meta(conn)
    elif not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_imports'"
    ).fetchone():
        return []
    cur = conn.execute(
        "SELECT dataset, year, geo, table_name, rows, source_url, "
        "imported_at FROM source_imports ORDER BY dataset, year, geo"
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def latest_table(conn, dataset: str, geo: str, read_only: bool = False):
    """Table name of the newest imported year of a dataset/geo, or None."""
    if not read_only:
        ensure_meta(conn)
    elif not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_imports'"
    ).fetchone():
        return None
    row = conn.execute(
        "SELECT table_name FROM source_imports WHERE dataset = ? AND geo = ? "
        "ORDER BY year DESC LIMIT 1", (dataset, geo)).fetchone()
    return row[0] if row else None


def table_columns(conn, table: str) -> list:
    """Column names of a table, in order."""
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
