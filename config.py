"""Configuration and constants for the Polymarket arbitrage bot."""

import os
from dataclasses import dataclass, field

# --- Trading thresholds ---
MIN_EDGE_PCT = 5.0             # Minimum edge to execute (%)
MAX_POSITION_PCT = 8.0         # Max position size as % of portfolio
MIN_CONFIDENCE = 85.0          # Minimum confidence score (%)
MIN_ODDS_LAG_PCT = 3.0         # Minimum Polymarket-CEX lag to flag opportunity (%)
KELLY_FRACTION = 0.5           # Half-Kelly

# --- Risk management ---
MAX_DAILY_DRAWDOWN_PCT = 20.0  # Kill switch threshold (%)

# --- Rate limiting ---
CLOB_POLL_INTERVAL = 1.0       # Seconds between CLOB polls
BINANCE_RECONNECT_DELAY = 5.0  # Seconds before WS reconnect
MAX_RETRIES = 5
RETRY_BASE_DELAY = 1.0         # Exponential backoff base (seconds)

# --- Polymarket contract identifiers ---
# These should be updated with actual condition IDs from Polymarket
CONTRACTS: dict[str, dict] = {
    "BTC_5m_up": {"asset": "BTC", "duration": "5m", "direction": "up", "condition_id": ""},
    "BTC_5m_down": {"asset": "BTC", "duration": "5m", "direction": "down", "condition_id": ""},
    "BTC_15m_up": {"asset": "BTC", "duration": "15m", "direction": "up", "condition_id": ""},
    "BTC_15m_down": {"asset": "BTC", "duration": "15m", "direction": "down", "condition_id": ""},
    "ETH_5m_up": {"asset": "ETH", "duration": "5m", "direction": "up", "condition_id": ""},
    "ETH_5m_down": {"asset": "ETH", "duration": "5m", "direction": "down", "condition_id": ""},
    "ETH_15m_up": {"asset": "ETH", "duration": "15m", "direction": "up", "condition_id": ""},
    "ETH_15m_down": {"asset": "ETH", "duration": "15m", "direction": "down", "condition_id": ""},
}

# --- Binance WebSocket ---
BINANCE_WS_URL = "wss://stream.binance.com:9443"
BINANCE_STREAMS = ["btcusdt@trade", "ethusdt@trade"]


@dataclass
class EnvConfig:
    """Loaded from environment variables."""
    poly_api_key: str = ""
    poly_api_secret: str = ""
    poly_passphrase: str = ""
    poly_clob_url: str = "https://clob.polymarket.com"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    live_flags: list[bool] = field(default_factory=lambda: [False, False, False])

    @classmethod
    def from_env(cls) -> "EnvConfig":
        return cls(
            poly_api_key=os.getenv("POLY_API_KEY", ""),
            poly_api_secret=os.getenv("POLY_API_SECRET", ""),
            poly_passphrase=os.getenv("POLY_PASSPHRASE", ""),
            poly_clob_url=os.getenv("POLY_CLOB_URL", "https://clob.polymarket.com"),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
            live_flags=[
                os.getenv("LIVE_TRADING_FLAG_1", "false").lower() == "true",
                os.getenv("LIVE_TRADING_FLAG_2", "false").lower() == "true",
                os.getenv("LIVE_TRADING_FLAG_3", "false").lower() == "true",
            ],
        )

    @property
    def is_live(self) -> bool:
        return all(self.live_flags)
