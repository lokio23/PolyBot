"""Terminal dashboard using Rich: P&L, win rate, open positions, recent trades."""

import asyncio

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from database import TradeDB
from risk import RiskManager


class Dashboard:
    def __init__(self, db: TradeDB, risk: RiskManager, is_live: bool) -> None:
        self.db = db
        self.risk = risk
        self.is_live = is_live
        self.console = Console()
        self._running = False
        self._binance_prices: dict[str, float] = {}
        self._poly_odds: dict[str, float] = {}

    def update_prices(self, prices: dict[str, float], odds: dict[str, float]) -> None:
        self._binance_prices = prices
        self._poly_odds = odds

    async def _build_layout(self) -> Layout:
        layout = Layout()
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body"),
            Layout(name="footer", size=3),
        )
        layout["body"].split_row(
            Layout(name="left"),
            Layout(name="right"),
        )

        # Header
        mode = "[bold red]LIVE[/]" if self.is_live else "[bold green]PAPER[/]"
        header_text = Text.from_markup(
            f" PolyBot Arbitrage Dashboard | Mode: {mode}"
            f" | Balance: ${self.risk.portfolio_value:,.2f}"
            f" | Drawdown: {self.risk.current_drawdown_pct:.1f}%"
        )
        if self.risk.killed:
            header_text.append(" | KILLED", style="bold red")
        layout["header"].update(Panel(header_text, title="PolyBot"))

        # Left: Stats + Open Positions
        stats_table = Table(title="Stats", show_header=False, expand=True)
        stats_table.add_column("Metric", style="cyan")
        stats_table.add_column("Value", style="white")

        total_pnl = await self.db.get_total_pnl()
        win_rate = await self.db.get_win_rate()
        open_pos = await self.db.get_open_positions()

        stats_table.add_row("Total P&L", f"${total_pnl:,.2f}")
        stats_table.add_row("Win Rate", f"{win_rate:.1f}%")
        stats_table.add_row("Open Positions", str(len(open_pos)))
        stats_table.add_row("Portfolio", f"${self.risk.portfolio_value:,.2f}")

        for asset in ("BTC", "ETH"):
            price = self._binance_prices.get(asset, 0)
            if price:
                stats_table.add_row(f"{asset} Price", f"${price:,.2f}")

        pos_table = Table(title="Open Positions", expand=True)
        pos_table.add_column("Contract", style="cyan")
        pos_table.add_column("Side")
        pos_table.add_column("Size", justify="right")
        pos_table.add_column("Edge", justify="right")

        for pos in open_pos[:10]:
            pos_table.add_row(
                pos["contract_id"][:20],
                pos["side"],
                f"${pos['size_usd']:.2f}",
                f"{pos['edge_pct']:.1f}%",
            )

        left_layout = Layout()
        left_layout.split_column(
            Layout(Panel(stats_table), ratio=1),
            Layout(Panel(pos_table), ratio=2),
        )
        layout["left"].update(left_layout)

        # Right: Recent Trades
        trades_table = Table(title="Last 10 Trades", expand=True)
        trades_table.add_column("Asset")
        trades_table.add_column("Dir")
        trades_table.add_column("Side")
        trades_table.add_column("Size", justify="right")
        trades_table.add_column("Edge", justify="right")
        trades_table.add_column("P&L", justify="right")
        trades_table.add_column("Status")

        recent = await self.db.get_recent_trades(10)
        for t in recent:
            pnl_style = "green" if t["pnl"] > 0 else "red" if t["pnl"] < 0 else "white"
            trades_table.add_row(
                t["asset"],
                t["direction"],
                t["side"],
                f"${t['size_usd']:.2f}",
                f"{t['edge_pct']:.1f}%",
                f"[{pnl_style}]${t['pnl']:.2f}[/]",
                t["status"],
            )

        layout["right"].update(Panel(trades_table))

        # Footer
        layout["footer"].update(
            Panel(Text.from_markup(" Press [bold]Ctrl+C[/] to stop"))
        )

        return layout

    async def run(self) -> None:
        self._running = True
        with Live(console=self.console, refresh_per_second=1, screen=True) as live:
            while self._running:
                try:
                    layout = await self._build_layout()
                    live.update(layout)
                except Exception:
                    pass
                await asyncio.sleep(1)

    def stop(self) -> None:
        self._running = False
