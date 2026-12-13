"""SQLite database connection helpers."""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "us_data.db"


def get_db(check_same_thread: bool = True):
    """Return a sqlite3 connection with row factory."""
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    return conn


def get_columns():
    """Return list of all column names in zip_data table."""
    conn = get_db()
    cur = conn.execute("PRAGMA table_info(zip_data)")
    cols = [row["name"] for row in cur.fetchall()]
    conn.close()
    return cols
