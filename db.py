"""Database layer for Wallet Activity Scanner Telegram Bot.

Stores user watchlists, tracked wallet addresses, and notification preferences.
Uses Python's built-in sqlite3.
"""

from contextlib import closing
import os
import sqlite3
from typing import Dict, List

DB_PATH = os.path.join(os.path.dirname(__file__), "scanner_bot.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create database tables if they do not exist."""
    with closing(get_connection()) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                address TEXT NOT NULL,
                label TEXT,
                last_balance_eth REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, address)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id INTEGER PRIMARY KEY,
                notifications_enabled INTEGER DEFAULT 1,
                alert_min_eth_change REAL DEFAULT 0.001,
                last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.commit()


def add_to_watchlist(user_id: int, address: str, label: str = "", balance_eth: float = 0.0) -> bool:
    """Insert or update a wallet address in the user's watchlist."""
    norm_addr = address.lower()
    with closing(get_connection()) as conn:
        try:
            conn.execute(
                """
                INSERT INTO watchlist (user_id, address, label, last_balance_eth)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, address) DO UPDATE SET
                    label = COALESCE(NULLIF(excluded.label, ''), watchlist.label),
                    last_balance_eth = excluded.last_balance_eth
                """,
                (user_id, norm_addr, label, balance_eth),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            return False


def remove_from_watchlist(user_id: int, address: str) -> bool:
    """Remove a wallet address from user's watchlist."""
    norm_addr = address.lower()
    with closing(get_connection()) as conn:
        cursor = conn.execute(
            "DELETE FROM watchlist WHERE user_id = ? AND address = ?",
            (user_id, norm_addr),
        )
        conn.commit()
        return cursor.rowcount > 0


def get_user_watchlist(user_id: int) -> List[Dict]:
    """Get all wallets tracked by a user."""
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT * FROM watchlist WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_all_unique_tracked_addresses() -> List[str]:
    """Get list of unique addresses being monitored across all users."""
    with closing(get_connection()) as conn:
        rows = conn.execute("SELECT DISTINCT address FROM watchlist").fetchall()
        return [r["address"] for r in rows]


def get_subscribers_for_address(address: str) -> List[Dict]:
    """Get all user subscriptions for an address."""
    with closing(get_connection()) as conn:
        rows = conn.execute(
            """
            SELECT w.*, COALESCE(s.notifications_enabled, 1) as notifications_enabled,
                   COALESCE(s.alert_min_eth_change, 0.001) as alert_min_eth_change
            FROM watchlist w
            LEFT JOIN user_settings s ON w.user_id = s.user_id
            WHERE w.address = ?
            """,
            (address.lower(),),
        ).fetchall()
        return [dict(r) for r in rows]


def update_wallet_balance(user_id: int, address: str, new_balance_eth: float) -> None:
    """Update last known balance for a watched wallet."""
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE watchlist SET last_balance_eth = ? WHERE user_id = ? AND address = ?",
            (new_balance_eth, user_id, address.lower()),
        )
        conn.commit()
