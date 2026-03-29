"""Telegram alert system for trade notifications and drawdown warnings."""

import asyncio
import logging
from typing import Any

import aiohttp

logger = logging.getLogger("polybot.alerts")


class TelegramAlerter:
    def __init__(self, bot_token: str, chat_id: str):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.enabled = bool(bot_token and chat_id)
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def send(self, message: str, parse_mode: str = "HTML") -> None:
        if not self.enabled:
            logger.info("[Telegram disabled] %s", message)
            return
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "parse_mode": parse_mode,
        }
        for attempt in range(3):
            try:
                session = await self._get_session()
                async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        return
                    body = await resp.text()
                    logger.warning("Telegram API %d: %s", resp.status, body)
            except Exception as e:
                logger.warning("Telegram send attempt %d failed: %s", attempt + 1, e)
            await asyncio.sleep(2 ** attempt)
        logger.error("Failed to send Telegram alert after 3 attempts")

    async def trade_alert(self, trade: dict[str, Any]) -> None:
        mode = "PAPER" if trade.get("is_paper") else "LIVE"
        msg = (
            f"<b>[{mode} TRADE]</b>\n"
            f"Asset: {trade['asset']} | {trade['direction']} {trade['duration']}\n"
            f"Side: {trade['side']}\n"
            f"Poly odds: {trade['poly_odds']:.2%}\n"
            f"CEX prob: {trade['cex_implied_prob']:.2%}\n"
            f"Edge: {trade['edge_pct']:.1f}%\n"
            f"Confidence: {trade['confidence']:.1f}%\n"
            f"Size: ${trade['size_usd']:.2f}\n"
            f"Kelly: {trade['kelly_fraction']:.2f}"
        )
        await self.send(msg)

    async def drawdown_alert(self, drawdown_pct: float, daily_pnl: float) -> None:
        msg = (
            f"<b>⚠️ DRAWDOWN ALERT</b>\n"
            f"Daily drawdown: {drawdown_pct:.1f}%\n"
            f"Daily P&L: ${daily_pnl:.2f}"
        )
        await self.send(msg)

    async def kill_switch_alert(self, drawdown_pct: float) -> None:
        msg = (
            f"<b>🛑 KILL SWITCH ACTIVATED</b>\n"
            f"Daily drawdown hit {drawdown_pct:.1f}%\n"
            f"All trading halted."
        )
        await self.send(msg)
