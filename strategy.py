"""Arbitrage strategy: detects Polymarket-CEX lag and sizes via half-Kelly."""

import logging
import math
import time
from dataclasses import dataclass
from typing import Any

from config import (
    CONTRACTS,
    KELLY_FRACTION,
    MAX_POSITION_PCT,
    MIN_CONFIDENCE,
    MIN_EDGE_PCT,
    MIN_ODDS_LAG_PCT,
)

logger = logging.getLogger("polybot.strategy")


@dataclass
class Signal:
    contract_name: str
    asset: str
    direction: str
    duration: str
    side: str           # "buy" or "sell" on Polymarket
    poly_odds: float    # current Polymarket implied probability
    cex_implied_prob: float  # our estimate from CEX price movement
    edge_pct: float
    confidence: float
    kelly_size: float   # fraction of bankroll
    size_usd: float     # dollar amount
    timestamp: float


class ArbitrageStrategy:
    def __init__(self, portfolio_value: float) -> None:
        self.portfolio_value = portfolio_value
        self._price_history: dict[str, list[tuple[float, float]]] = {}  # asset -> [(ts, price)]
        self._history_window = 900  # 15 minutes of price data

    def update_price(self, asset: str, price: float) -> None:
        now = time.time()
        if asset not in self._price_history:
            self._price_history[asset] = []
        hist = self._price_history[asset]
        hist.append((now, price))
        # Trim old data
        cutoff = now - self._history_window
        self._price_history[asset] = [(t, p) for t, p in hist if t >= cutoff]

    def _compute_cex_implied_probability(
        self, asset: str, direction: str, duration: str
    ) -> float | None:
        """Estimate probability of asset going up/down in the given window
        based on recent CEX price momentum and volatility."""
        hist = self._price_history.get(asset, [])
        if len(hist) < 10:
            return None

        prices = [p for _, p in hist]
        current = prices[-1]

        # Use recent returns to estimate short-term momentum
        window = min(len(prices), 60)
        recent = prices[-window:]
        returns = [(recent[i] - recent[i - 1]) / recent[i - 1] for i in range(1, len(recent))]

        if not returns:
            return None

        mean_ret = sum(returns) / len(returns)
        variance = sum((r - mean_ret) ** 2 for r in returns) / len(returns)
        std_ret = math.sqrt(variance) if variance > 0 else 0.0001

        # Scale momentum to the contract duration
        duration_minutes = 5 if "5m" in duration else 15
        # Rough scaling: assume each tick ~1s, scale mean/std
        ticks_in_duration = duration_minutes * 60
        scale = math.sqrt(ticks_in_duration / max(len(returns), 1))

        scaled_mean = mean_ret * ticks_in_duration
        scaled_std = std_ret * scale

        if scaled_std < 1e-10:
            return None

        # Z-score for price going up
        z = scaled_mean / scaled_std

        # Approximate normal CDF using logistic approximation
        prob_up = 1.0 / (1.0 + math.exp(-1.7 * z))
        prob_up = max(0.01, min(0.99, prob_up))

        if direction == "up":
            return prob_up
        return 1.0 - prob_up

    def _confidence_score(self, asset: str) -> float:
        """Confidence based on data freshness and quantity."""
        hist = self._price_history.get(asset, [])
        if not hist:
            return 0.0

        data_points = len(hist)
        freshness = time.time() - hist[-1][0]

        # More data = higher confidence, stale data = lower
        qty_score = min(data_points / 100, 1.0) * 50
        fresh_score = max(0, 50 - freshness * 5)  # lose 5 pts per second of staleness

        return min(qty_score + fresh_score, 100.0)

    def evaluate(self, poly_odds: dict[str, float], cex_prices: dict[str, float]) -> list[Signal]:
        """Check all contracts for arbitrage signals."""
        signals: list[Signal] = []

        for name, info in CONTRACTS.items():
            if not info.get("condition_id"):
                continue

            asset = info["asset"]
            direction = info["direction"]
            duration = info["duration"]

            if name not in poly_odds:
                continue
            if asset not in cex_prices:
                continue

            poly_prob = poly_odds[name]
            cex_prob = self._compute_cex_implied_probability(asset, direction, duration)
            if cex_prob is None:
                continue

            # Check for lag
            lag_pct = abs(poly_prob - cex_prob) * 100
            if lag_pct < MIN_ODDS_LAG_PCT:
                continue

            # Determine edge and side
            if cex_prob > poly_prob:
                side = "buy"
                edge_pct = (cex_prob - poly_prob) * 100
            else:
                side = "sell"
                edge_pct = (poly_prob - cex_prob) * 100

            if edge_pct < MIN_EDGE_PCT:
                continue

            confidence = self._confidence_score(asset)
            if confidence < MIN_CONFIDENCE:
                continue

            # Half-Kelly sizing
            # Kelly: f = (bp - q) / b where b = odds, p = our prob, q = 1-p
            if side == "buy":
                b = (1.0 / poly_prob) - 1.0 if poly_prob > 0 else 0
                p = cex_prob
            else:
                b = (1.0 / (1.0 - poly_prob)) - 1.0 if poly_prob < 1 else 0
                p = 1.0 - cex_prob

            q = 1.0 - p
            if b <= 0:
                continue

            kelly_full = (b * p - q) / b
            if kelly_full <= 0:
                continue

            kelly_size = kelly_full * KELLY_FRACTION
            max_size_frac = MAX_POSITION_PCT / 100.0
            kelly_size = min(kelly_size, max_size_frac)
            size_usd = kelly_size * self.portfolio_value

            signals.append(Signal(
                contract_name=name,
                asset=asset,
                direction=direction,
                duration=duration,
                side=side,
                poly_odds=poly_prob,
                cex_implied_prob=cex_prob,
                edge_pct=edge_pct,
                confidence=confidence,
                kelly_size=kelly_size,
                size_usd=size_usd,
                timestamp=time.time(),
            ))

        return signals
