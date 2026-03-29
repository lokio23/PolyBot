"""SQLite trade logger with full position history."""

import aiosqlite
import json
import time
from pathlib import Path

DB_PATH = Path(__file__).parent / "trades.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp REAL NOT NULL,
    contract_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    direction TEXT NOT NULL,
    duration TEXT NOT NULL,
    side TEXT NOT NULL,
    poly_odds REAL NOT NULL,
    cex_implied_prob REAL NOT NULL,
    edge_pct REAL NOT NULL,
    confidence REAL NOT NULL,
    size_usd REAL NOT NULL,
    kelly_fraction REAL NOT NULL,
    is_paper INTEGER NOT NULL DEFAULT 1,
    pnl REAL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'open',
    meta TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS daily_pnl (
    date TEXT PRIMARY KEY,
    realized_pnl REAL NOT NULL DEFAULT 0.0,
    peak_balance REAL NOT NULL DEFAULT 0.0
);
"""


class TradeDB:
    def __init__(self, db_path: str | Path = DB_PATH):
        self.db_path = str(db_path)
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        await self._db.executescript(SCHEMA)
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    async def log_trade(
        self,
        contract_id: str,
        asset: str,
        direction: str,
        duration: str,
        side: str,
        poly_odds: float,
        cex_implied_prob: float,
        edge_pct: float,
        confidence: float,
        size_usd: float,
        kelly_fraction: float,
        is_paper: bool,
        meta: dict | None = None,
    ) -> int:
        assert self._db is not None
        cursor = await self._db.execute(
            """INSERT INTO trades
               (timestamp, contract_id, asset, direction, duration, side,
                poly_odds, cex_implied_prob, edge_pct, confidence,
                size_usd, kelly_fraction, is_paper, meta)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                time.time(), contract_id, asset, direction, duration, side,
                poly_odds, cex_implied_prob, edge_pct, confidence,
                size_usd, kelly_fraction, int(is_paper),
                json.dumps(meta or {}),
            ),
        )
        await self._db.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def update_trade(self, trade_id: int, pnl: float, status: str) -> None:
        assert self._db is not None
        await self._db.execute(
            "UPDATE trades SET pnl = ?, status = ? WHERE id = ?",
            (pnl, status, trade_id),
        )
        await self._db.commit()

    async def get_open_positions(self) -> list[dict]:
        assert self._db is not None
        cursor = await self._db.execute(
            "SELECT * FROM trades WHERE status = 'open' ORDER BY timestamp DESC"
        )
        cols = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        return [dict(zip(cols, row)) for row in rows]

    async def get_recent_trades(self, limit: int = 10) -> list[dict]:
        assert self._db is not None
        cursor = await self._db.execute(
            "SELECT * FROM trades ORDER BY timestamp DESC LIMIT ?", (limit,)
        )
        cols = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        return [dict(zip(cols, row)) for row in rows]

    async def get_total_pnl(self) -> float:
        assert self._db is not None
        cursor = await self._db.execute("SELECT COALESCE(SUM(pnl), 0) FROM trades")
        row = await cursor.fetchone()
        return row[0] if row else 0.0

    async def get_win_rate(self) -> float:
        assert self._db is not None
        cursor = await self._db.execute(
            "SELECT COUNT(*) FROM trades WHERE status = 'closed'"
        )
        total = (await cursor.fetchone())[0]
        if total == 0:
            return 0.0
        cursor = await self._db.execute(
            "SELECT COUNT(*) FROM trades WHERE status = 'closed' AND pnl > 0"
        )
        wins = (await cursor.fetchone())[0]
        return (wins / total) * 100

    async def get_daily_pnl(self, date_str: str) -> float:
        assert self._db is not None
        cursor = await self._db.execute(
            "SELECT realized_pnl FROM daily_pnl WHERE date = ?", (date_str,)
        )
        row = await cursor.fetchone()
        return row[0] if row else 0.0

    async def update_daily_pnl(self, date_str: str, pnl: float, peak: float) -> None:
        assert self._db is not None
        await self._db.execute(
            """INSERT INTO daily_pnl (date, realized_pnl, peak_balance)
               VALUES (?, ?, ?)
               ON CONFLICT(date) DO UPDATE SET
                 realized_pnl = ?, peak_balance = ?""",
            (date_str, pnl, peak, pnl, peak),
        )
        await self._db.commit()
