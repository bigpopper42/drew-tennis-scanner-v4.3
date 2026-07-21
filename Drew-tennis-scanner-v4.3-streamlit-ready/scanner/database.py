import sqlite3
from pathlib import Path
from typing import Dict

import pandas as pd

DB_PATH = Path("data/scanner.db")

BASE_COLUMNS = {
    "player": "TEXT",
    "opponent": "TEXT",
    "tournament": "TEXT",
    "event_type": "TEXT",
    "league": "TEXT",
    "competition_group": "TEXT",
    "market_price_cents": "REAL",
    "status": "TEXT",
    "stability_score": "REAL",
    "required_score": "REAL",
    "stake_pct": "REAL",
    "stake_amount": "REAL",
    "bankroll": "REAL",
    "notes": "TEXT",
    "source": "TEXT DEFAULT 'manual'",
    "market_title": "TEXT",
    "market_slug": "TEXT",
    "market_side": "TEXT",
    "result": "TEXT DEFAULT 'OPEN'",
    "pnl": "REAL DEFAULT 0",
}


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=20)
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def init_db() -> None:
    with _connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS recommendations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                player TEXT,
                opponent TEXT,
                tournament TEXT,
                event_type TEXT,
                league TEXT,
                competition_group TEXT,
                market_price_cents REAL,
                status TEXT,
                stability_score REAL,
                required_score REAL,
                stake_pct REAL,
                stake_amount REAL,
                bankroll REAL,
                notes TEXT,
                source TEXT DEFAULT 'manual',
                market_title TEXT,
                market_slug TEXT,
                market_side TEXT,
                result TEXT DEFAULT 'OPEN',
                pnl REAL DEFAULT 0
            )
            """
        )
        existing = {row[1] for row in connection.execute("PRAGMA table_info(recommendations)")}
        for column, column_type in BASE_COLUMNS.items():
            if column not in existing:
                connection.execute(f"ALTER TABLE recommendations ADD COLUMN {column} {column_type}")
        connection.commit()


def save_recommendation(record: Dict) -> int:
    init_db()
    columns = [
        "player", "opponent", "tournament", "event_type", "league",
        "competition_group", "market_price_cents", "status",
        "stability_score", "required_score", "stake_pct", "stake_amount",
        "bankroll", "notes", "source", "market_title", "market_slug", "market_side",
    ]
    values = [record.get(column) for column in columns]
    with _connect() as connection:
        cursor = connection.execute(
            f"INSERT INTO recommendations ({','.join(columns)}) VALUES ({','.join(['?'] * len(columns))})",
            values,
        )
        connection.commit()
        return int(cursor.lastrowid)


def load_recommendations() -> pd.DataFrame:
    init_db()
    with _connect() as connection:
        return pd.read_sql_query("SELECT * FROM recommendations ORDER BY id DESC", connection)


def update_result(row_id: int, result: str, pnl: float) -> bool:
    with _connect() as connection:
        cursor = connection.execute(
            "UPDATE recommendations SET result=?, pnl=? WHERE id=?",
            (result, pnl, row_id),
        )
        connection.commit()
        return cursor.rowcount > 0


def delete_recommendation(row_id: int) -> bool:
    with _connect() as connection:
        cursor = connection.execute("DELETE FROM recommendations WHERE id=?", (row_id,))
        connection.commit()
        return cursor.rowcount > 0
