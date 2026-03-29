"""Main bot orchestrator: ties together feeds, strategy, risk, execution, and dashboard."""

import asyncio
import logging
import signal
import sys
import time
from datetime import datetime, timezone

from alerts import TelegramAlerter
from config import CONTRACTS, EnvConfig
from dashboard import Dashboard
from database import TradeDB
from feeds import BinanceFeed, PolymarketFeed
from risk import RiskManager
from strategy import ArbitrageStrategy, Signal

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler("polybot.log"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("polybot")

INITIAL_PORTFOLIO = 10_000.0  # Default starting portfolio for paper trading


class PolyBot:
    def __init__(self) -> None:
        self.cfg = EnvConfig.from_env()
        self.db = TradeDB()
        self.risk = RiskManager(self.db, INITIAL_PORTFOLIO)
        self.strategy = ArbitrageStrategy(INITIAL_PORTFOLIO)
        self.alerter = TelegramAlerter(self.cfg.telegram_bot_token, self.cfg.telegram_chat_id)
        self.binance = BinanceFeed()
        self.polymarket = PolymarketFeed(self.cfg.poly_clob_url, self.cfg.poly_api_key)
        self.dashboard = Dashboard(self.db, self.risk, self.cfg.is_live)
        self._running = False
        self._last_eval = 0.0
        self._eval_interval = 1.0  # seconds between strategy evaluations

    async def _on_binance_price(self, asset: str, price: float) -> None:
        self.strategy.update_price(asset, price)

    async def _execute_signal(self, sig: Signal) -> None:
        """Execute a trade signal (paper or live)."""
        if self.risk.killed:
            logger.warning("Kill switch active, skipping signal %s", sig.contract_name)
            return

        if not self.risk.check_position_limit(sig.size_usd):
            logger.info("Position limit exceeded for %s, skipping", sig.contract_name)
            return

        is_paper = not self.cfg.is_live
        mode = "PAPER" if is_paper else "LIVE"

        logger.info(
            "[%s] %s %s on %s | edge=%.1f%% conf=%.1f%% size=$%.2f kelly=%.3f",
            mode, sig.side.upper(), sig.contract_name, sig.asset,
            sig.edge_pct, sig.confidence, sig.size_usd, sig.kelly_size,
        )

        if self.cfg.is_live:
            # Live execution via py-clob-client would go here
            # For safety, this requires all three flags to be true
            logger.info("LIVE order would be placed here for %s", sig.contract_name)

        trade_id = await self.db.log_trade(
            contract_id=sig.contract_name,
            asset=sig.asset,
            direction=sig.direction,
            duration=sig.duration,
            side=sig.side,
            poly_odds=sig.poly_odds,
            cex_implied_prob=sig.cex_implied_prob,
            edge_pct=sig.edge_pct,
            confidence=sig.confidence,
            size_usd=sig.size_usd,
            kelly_fraction=sig.kelly_size,
            is_paper=is_paper,
        )

        trade_data = {
            "trade_id": trade_id,
            "asset": sig.asset,
            "direction": sig.direction,
            "duration": sig.duration,
            "side": sig.side,
            "poly_odds": sig.poly_odds,
            "cex_implied_prob": sig.cex_implied_prob,
            "edge_pct": sig.edge_pct,
            "confidence": sig.confidence,
            "size_usd": sig.size_usd,
            "kelly_fraction": sig.kelly_size,
            "is_paper": is_paper,
        }
        await self.alerter.trade_alert(trade_data)

    async def _strategy_loop(self) -> None:
        """Periodically evaluate strategy and execute signals."""
        while self._running:
            now = time.time()
            if now - self._last_eval < self._eval_interval:
                await asyncio.sleep(0.1)
                continue

            self._last_eval = now

            # Check kill switch
            if self.risk.check_kill_switch():
                dd = self.risk.current_drawdown_pct
                await self.alerter.kill_switch_alert(dd)
                await asyncio.sleep(60)  # Check again in a minute
                continue

            # Check drawdown warning (at 15%)
            dd = self.risk.current_drawdown_pct
            if dd >= 15.0:
                daily_pnl = self.risk.portfolio_value - self.risk.starting_balance
                await self.alerter.drawdown_alert(dd, daily_pnl)

            # Evaluate signals
            signals = self.strategy.evaluate(
                self.polymarket.odds,
                self.binance.prices,
            )

            for sig in signals:
                await self._execute_signal(sig)

            # Update dashboard
            self.dashboard.update_prices(self.binance.prices, self.polymarket.odds)

            await asyncio.sleep(self._eval_interval)

    async def run(self) -> None:
        logger.info("=" * 60)
        logger.info("PolyBot starting up")
        logger.info("Mode: %s", "LIVE" if self.cfg.is_live else "PAPER")
        logger.info("Portfolio: $%.2f", self.risk.portfolio_value)
        logger.info("=" * 60)

        if self.cfg.is_live:
            logger.warning("LIVE TRADING ENABLED - All 3 flags are set!")
        else:
            logger.info(
                "Paper trading mode. Set all 3 LIVE_TRADING_FLAG env vars to 'true' for live."
            )

        await self.db.connect()
        self._running = True

        # Register Binance price callback
        self.binance.on_price(self._on_binance_price)

        # Set up signal handlers for graceful shutdown
        loop = asyncio.get_running_loop()
        for sig_name in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig_name, lambda: asyncio.create_task(self.shutdown()))

        tasks = [
            asyncio.create_task(self.binance.start(), name="binance_feed"),
            asyncio.create_task(self.polymarket.start(), name="poly_feed"),
            asyncio.create_task(self._strategy_loop(), name="strategy"),
            asyncio.create_task(self.dashboard.run(), name="dashboard"),
        ]

        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            logger.info("Tasks cancelled, shutting down...")
        finally:
            await self.cleanup()

    async def shutdown(self) -> None:
        logger.info("Shutdown requested...")
        self._running = False
        self.binance.stop()
        self.polymarket.stop()
        self.dashboard.stop()

        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()

    async def cleanup(self) -> None:
        await self.polymarket.close()
        await self.alerter.close()
        await self.db.close()
        logger.info("PolyBot shut down cleanly.")


def main() -> None:
    bot = PolyBot()
    asyncio.run(bot.run())


if __name__ == "__main__":
    main()
