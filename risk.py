"""Risk management: kill switch, drawdown tracking, position limits."""

import logging
import time
from datetime import datetime, timezone

from config import MAX_DAILY_DRAWDOWN_PCT, MAX_POSITION_PCT
from database import TradeDB

logger = logging.getLogger("polybot.risk")


class RiskManager:
    def __init__(self, db: TradeDB, portfolio_value: float) -> None:
        self.db = db
        self.portfolio_value = portfolio_value
        self.starting_balance = portfolio_value
        self.peak_balance = portfolio_value
        self.killed = False
        self._kill_reason = ""

    @property
    def current_drawdown_pct(self) -> float:
        if self.peak_balance <= 0:
            return 0.0
        return ((self.peak_balance - self.portfolio_value) / self.peak_balance) * 100

    def update_balance(self, new_balance: float) -> None:
        self.portfolio_value = new_balance
        if new_balance > self.peak_balance:
            self.peak_balance = new_balance

    def check_kill_switch(self) -> bool:
        """Returns True if trading should be halted."""
        if self.killed:
            return True

        dd = self.current_drawdown_pct
        if dd >= MAX_DAILY_DRAWDOWN_PCT:
            self.killed = True
            self._kill_reason = f"Daily drawdown {dd:.1f}% >= {MAX_DAILY_DRAWDOWN_PCT}%"
            logger.critical("KILL SWITCH: %s", self._kill_reason)
            return True
        return False

    def check_position_limit(self, size_usd: float) -> bool:
        """Returns True if the position size is within limits."""
        max_usd = self.portfolio_value * (MAX_POSITION_PCT / 100.0)
        if size_usd > max_usd:
            logger.warning(
                "Position $%.2f exceeds limit $%.2f (%.1f%% of $%.2f)",
                size_usd, max_usd, MAX_POSITION_PCT, self.portfolio_value,
            )
            return False
        return True

    async def record_pnl(self, pnl: float) -> None:
        self.update_balance(self.portfolio_value + pnl)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        daily = await self.db.get_daily_pnl(today)
        new_daily = daily + pnl
        await self.db.update_daily_pnl(today, new_daily, self.peak_balance)

    def reset_daily(self) -> None:
        """Reset for a new trading day."""
        self.peak_balance = self.portfolio_value
        self.killed = False
        self._kill_reason = ""
        logger.info("Daily risk reset. Balance: $%.2f", self.portfolio_value)
