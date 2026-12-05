from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .domain import Signal, utc_now_iso


class TradingRepository:
    def __init__(self, db_path: str, starting_balance: float) -> None:
        self.db_path = db_path
        self.starting_balance = starting_balance
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.init_schema()
        self.ensure_account()

    def init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS account (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    balance_quote REAL NOT NULL,
                    realized_pnl REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_notional REAL NOT NULL,
                    fees_paid REAL NOT NULL DEFAULT 0,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT,
                    status TEXT NOT NULL,
                    peak_price REAL NOT NULL,
                    last_price REAL NOT NULL,
                    unrealized_pnl REAL NOT NULL DEFAULT 0,
                    realized_pnl REAL NOT NULL DEFAULT 0,
                    hold_reason TEXT,
                    signal_score REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    price REAL NOT NULL,
                    notional REAL NOT NULL,
                    fee REAL NOT NULL,
                    pnl REAL NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    action TEXT NOT NULL,
                    score REAL NOT NULL,
                    reasons TEXT NOT NULL,
                    metrics TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def ensure_account(self) -> None:
        now = utc_now_iso()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT id FROM account WHERE id = 1").fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO account (id, balance_quote, realized_pnl, created_at, updated_at)
                    VALUES (1, ?, 0, ?, ?)
                    """,
                    (self.starting_balance, now, now),
                )

    def get_account(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM account WHERE id = 1").fetchone()
            return dict(row)

    def update_account(self, balance_quote: float, realized_delta: float = 0.0) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE account
                SET balance_quote = ?,
                    realized_pnl = realized_pnl + ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (balance_quote, realized_delta, utc_now_iso()),
            )

    def add_position(
        self,
        symbol: str,
        quantity: float,
        entry_price: float,
        entry_notional: float,
        fee: float,
        signal_score: float,
    ) -> int:
        now = utc_now_iso()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO positions (
                    symbol, quantity, entry_price, entry_notional, fees_paid, opened_at,
                    status, peak_price, last_price, unrealized_pnl, hold_reason, signal_score
                )
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, 0, '', ?)
                """,
                (symbol, quantity, entry_price, entry_notional, fee, now, entry_price, entry_price, signal_score),
            )
            return int(cursor.lastrowid)

    def get_open_positions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM positions WHERE status = 'open' ORDER BY opened_at ASC"
            ).fetchall()
            return [dict(row) for row in rows]

    def get_position(self, position_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
            return dict(row) if row else None

    def update_position_mark(
        self,
        position_id: int,
        last_price: float,
        peak_price: float,
        unrealized_pnl: float,
        hold_reason: str,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE positions
                SET last_price = ?,
                    peak_price = ?,
                    unrealized_pnl = ?,
                    hold_reason = ?
                WHERE id = ?
                """,
                (last_price, peak_price, unrealized_pnl, hold_reason, position_id),
            )

    def close_position(
        self,
        position_id: int,
        exit_price: float,
        realized_pnl: float,
        fee: float,
        reason: str,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE positions
                SET status = 'closed',
                    closed_at = ?,
                    last_price = ?,
                    realized_pnl = ?,
                    fees_paid = fees_paid + ?,
                    hold_reason = ?
                WHERE id = ?
                """,
                (utc_now_iso(), exit_price, realized_pnl, fee, reason, position_id),
            )

    def add_trade(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        notional: float,
        fee: float,
        pnl: float,
        reason: str,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO trades (symbol, side, quantity, price, notional, fee, pnl, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (symbol, side, quantity, price, notional, fee, pnl, reason, utc_now_iso()),
            )

    def add_signal(self, signal: Signal) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO signals (symbol, action, score, reasons, metrics, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.symbol,
                    signal.action,
                    signal.score,
                    json.dumps(signal.reasons),
                    json.dumps(signal.metrics),
                    signal.created_at,
                ),
            )

    def recent_trades(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trades ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def recent_signals(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM signals ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        signals = []
        for row in rows:
            item = dict(row)
            item["reasons"] = json.loads(item["reasons"])
            item["metrics"] = json.loads(item["metrics"])
            signals.append(item)
        return signals

    def trade_stats_today(self) -> dict[str, Any]:
        day_prefix = utc_now_iso()[:10]
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS trades,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                    SUM(pnl) AS pnl
                FROM trades
                WHERE side = 'sell' AND created_at LIKE ?
                """,
                (f"{day_prefix}%",),
            ).fetchone()
        trades = int(row["trades"] or 0)
        wins = int(row["wins"] or 0)
        pnl = float(row["pnl"] or 0)
        return {
            "trades": trades,
            "wins": wins,
            "win_rate": (wins / trades * 100) if trades else 0.0,
            "pnl": pnl,
        }

    def realized_pnl_today(self) -> float:
        return float(self.trade_stats_today()["pnl"])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
