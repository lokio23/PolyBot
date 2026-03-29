"""Real-time price feeds: Binance WebSocket + Polymarket CLOB polling."""

import asyncio
import json
import logging
import time
from typing import Any, Callable, Coroutine

import aiohttp
import websockets
from websockets.exceptions import ConnectionClosed

from config import (
    BINANCE_STREAMS,
    BINANCE_WS_URL,
    BINANCE_RECONNECT_DELAY,
    CLOB_POLL_INTERVAL,
    CONTRACTS,
    MAX_RETRIES,
    RETRY_BASE_DELAY,
)

logger = logging.getLogger("polybot.feeds")


class BinanceFeed:
    """Streams real-time BTC and ETH trades from Binance via WebSocket."""

    def __init__(self) -> None:
        self.prices: dict[str, float] = {}  # e.g. {"BTC": 65000.0, "ETH": 3200.0}
        self.last_update: dict[str, float] = {}
        self._running = False
        self._callbacks: list[Callable[[str, float], Coroutine[Any, Any, None]]] = []

    def on_price(self, callback: Callable[[str, float], Coroutine[Any, Any, None]]) -> None:
        self._callbacks.append(callback)

    async def start(self) -> None:
        self._running = True
        streams = "/".join(BINANCE_STREAMS)
        url = f"{BINANCE_WS_URL}/stream?streams={streams}"

        while self._running:
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=10) as ws:
                    logger.info("Connected to Binance WebSocket")
                    async for raw_msg in ws:
                        if not self._running:
                            break
                        try:
                            msg = json.loads(raw_msg)
                            data = msg.get("data", {})
                            if data.get("e") == "trade":
                                symbol = data["s"]
                                price = float(data["p"])
                                asset = "BTC" if "BTC" in symbol else "ETH"
                                self.prices[asset] = price
                                self.last_update[asset] = time.time()
                                for cb in self._callbacks:
                                    asyncio.create_task(cb(asset, price))
                        except (KeyError, ValueError) as e:
                            logger.debug("Malformed Binance message: %s", e)
            except ConnectionClosed as e:
                logger.warning("Binance WS closed: %s", e)
            except Exception as e:
                logger.error("Binance WS error: %s", e)

            if self._running:
                logger.info("Reconnecting to Binance in %.0fs...", BINANCE_RECONNECT_DELAY)
                await asyncio.sleep(BINANCE_RECONNECT_DELAY)

    def stop(self) -> None:
        self._running = False


class PolymarketFeed:
    """Polls Polymarket CLOB API for contract odds."""

    def __init__(self, clob_url: str, api_key: str) -> None:
        self.clob_url = clob_url.rstrip("/")
        self.api_key = api_key
        self.odds: dict[str, float] = {}  # contract_name -> best bid/ask midpoint
        self._running = False
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            self._session = aiohttp.ClientSession(headers=headers)
        return self._session

    async def _fetch_orderbook(self, condition_id: str) -> dict | None:
        if not condition_id:
            return None
        url = f"{self.clob_url}/book"
        params = {"token_id": condition_id}

        for attempt in range(MAX_RETRIES):
            try:
                session = await self._get_session()
                async with session.get(
                    url, params=params,
                    timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    if resp.status == 429:
                        wait = RETRY_BASE_DELAY * (2 ** attempt)
                        logger.warning("CLOB rate limited, waiting %.1fs", wait)
                        await asyncio.sleep(wait)
                        continue
                    logger.warning("CLOB API %d for %s", resp.status, condition_id)
                    return None
            except Exception as e:
                logger.warning("CLOB fetch attempt %d error: %s", attempt + 1, e)
                await asyncio.sleep(RETRY_BASE_DELAY * (2 ** attempt))
        return None

    def _midpoint_from_book(self, book: dict) -> float | None:
        bids = book.get("bids", [])
        asks = book.get("asks", [])
        if not bids or not asks:
            return None
        best_bid = float(bids[0]["price"])
        best_ask = float(asks[0]["price"])
        return (best_bid + best_ask) / 2.0

    async def start(self) -> None:
        self._running = True
        logger.info("Starting Polymarket CLOB poller")

        while self._running:
            for name, info in CONTRACTS.items():
                if not self._running:
                    break
                cid = info.get("condition_id", "")
                if not cid:
                    continue
                book = await self._fetch_orderbook(cid)
                if book:
                    mid = self._midpoint_from_book(book)
                    if mid is not None:
                        self.odds[name] = mid
            await asyncio.sleep(CLOB_POLL_INTERVAL)

    async def close(self) -> None:
        self._running = False
        if self._session and not self._session.closed:
            await self._session.close()

    def stop(self) -> None:
        self._running = False
