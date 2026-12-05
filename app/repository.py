from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .domain import Signal, resolve_timezone, utc_now_iso


class TradingRepository:
    def __init__(self, db_path: str, starting_balance: float) -> None:
        self.db_path = db_path
        self.starting_balance = starting_balance
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._configure_connection()
        self.init_schema()
        self.ensure_account()

    def _configure_connection(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA foreign_keys=ON")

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
                    peak_net_pnl_percent REAL,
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

                CREATE INDEX IF NOT EXISTS idx_positions_status_opened
                    ON positions(status, opened_at);
                CREATE INDEX IF NOT EXISTS idx_trades_side_created
                    ON trades(side, created_at);
                CREATE INDEX IF NOT EXISTS idx_signals_created_id
                    ON signals(created_at DESC, id DESC);
                """
            )
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(positions)").fetchall()}
            if "peak_net_pnl_percent" not in columns:
                self._conn.execute("ALTER TABLE positions ADD COLUMN peak_net_pnl_percent REAL")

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

    def execute_buy_atomic(
        self,
        *,
        symbol: str,
        quantity: float,
        entry_price: float,
        entry_notional: float,
        fee: float,
        signal_score: float,
        reason: str,
    ) -> int:
        if entry_notional <= 0 or quantity <= 0 or entry_price <= 0:
            raise ValueError("invalid buy parameters")
        now = utc_now_iso()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT balance_quote FROM account WHERE id = 1").fetchone()
            balance = float(row["balance_quote"])
            if balance + 1e-8 < entry_notional:
                raise ValueError("insufficient quote balance for buy")

            new_balance = max(0.0, balance - entry_notional)
            self._conn.execute(
                """
                UPDATE account
                SET balance_quote = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (new_balance, now),
            )
            cursor = self._conn.execute(
                """
                INSERT INTO positions (
                    symbol, quantity, entry_price, entry_notional, fees_paid, opened_at,
                    status, peak_price, peak_net_pnl_percent, last_price, unrealized_pnl, hold_reason, signal_score
                )
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?, NULL, ?, 0, '', ?)
                """,
                (symbol, quantity, entry_price, entry_notional, fee, now, entry_price, entry_price, signal_score),
            )
            self._conn.execute(
                """
                INSERT INTO trades (symbol, side, quantity, price, notional, fee, pnl, reason, created_at)
                VALUES (?, 'buy', ?, ?, ?, ?, 0.0, ?, ?)
                """,
                (symbol, quantity, entry_price, entry_notional, fee, reason, now),
            )
            return int(cursor.lastrowid)

    def execute_sell_atomic(
        self,
        *,
        position_id: int,
        symbol: str,
        quantity: float,
        exit_price: float,
        net_quote: float,
        fee: float,
        pnl: float,
        reason: str,
    ) -> bool:
        if quantity <= 0 or exit_price <= 0:
            raise ValueError("invalid sell parameters")
        now = utc_now_iso()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE positions
                SET status = 'closed',
                    closed_at = ?,
                    last_price = ?,
                    unrealized_pnl = 0,
                    realized_pnl = ?,
                    fees_paid = fees_paid + ?,
                    hold_reason = ?
                WHERE id = ? AND status = 'open'
                """,
                (now, exit_price, pnl, fee, reason, position_id),
            )
            if cursor.rowcount != 1:
                return False

            self._conn.execute(
                """
                UPDATE account
                SET balance_quote = balance_quote + ?,
                    realized_pnl = realized_pnl + ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (net_quote, pnl, now),
            )
            self._conn.execute(
                """
                INSERT INTO trades (symbol, side, quantity, price, notional, fee, pnl, reason, created_at)
                VALUES (?, 'sell', ?, ?, ?, ?, ?, ?, ?)
                """,
                (symbol, quantity, exit_price, net_quote, fee, pnl, reason, now),
            )
            return True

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
                    status, peak_price, peak_net_pnl_percent, last_price, unrealized_pnl, hold_reason, signal_score
                )
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?, NULL, ?, 0, '', ?)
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
        peak_net_pnl_percent: float | None = None,
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE positions
                SET last_price = ?,
                    peak_price = ?,
                    peak_net_pnl_percent = COALESCE(?, peak_net_pnl_percent),
                    unrealized_pnl = ?,
                    hold_reason = ?
                WHERE id = ? AND status = 'open'
                """,
                (last_price, peak_price, peak_net_pnl_percent, unrealized_pnl, hold_reason, position_id),
            )

    def close_position(
        self,
        position_id: int,
        exit_price: float,
        realized_pnl: float,
        fee: float,
        reason: str,
    ) -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE positions
                SET status = 'closed',
                    closed_at = ?,
                    last_price = ?,
                    unrealized_pnl = 0,
                    realized_pnl = ?,
                    fees_paid = fees_paid + ?,
                    hold_reason = ?
                WHERE id = ? AND status = 'open'
                """,
                (utc_now_iso(), exit_price, realized_pnl, fee, reason, position_id),
            )
            return cursor.rowcount == 1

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

    def prune_signals(self, keep_limit: int = 5000) -> int:
        keep = max(100, int(keep_limit))
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                DELETE FROM signals
                WHERE id NOT IN (
                    SELECT id FROM signals ORDER BY id DESC LIMIT ?
                )
                """,
                (keep,),
            )
            return int(cursor.rowcount or 0)

    def recent_trades(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trades ORDER BY created_at DESC, id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def recent_signals(self, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM signals ORDER BY created_at DESC, id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        signals = []
        for row in rows:
            item = dict(row)
            item["reasons"] = json.loads(item["reasons"])
            item["metrics"] = json.loads(item["metrics"])
            signals.append(item)
        return signals

    def trade_stats_today(self, tz_name: str = "Asia/Jakarta") -> dict[str, Any]:
        tz = resolve_timezone(tz_name)
        now_local = datetime.now(tz)
        day_start_utc = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        day_end_utc = (day_start_utc + timedelta(days=1)).isoformat()
        day_start_iso = day_start_utc.isoformat()

        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS trades,
                    SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins,
                    SUM(pnl) AS pnl
                FROM trades
                WHERE side = 'sell' AND created_at >= ? AND created_at < ?
                """,
                (day_start_iso, day_end_utc),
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

    def realized_pnl_today(self, tz_name: str = "Asia/Jakarta") -> float:
        return float(self.trade_stats_today(tz_name=tz_name)["pnl"])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
