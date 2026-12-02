"""Curated liquid S&P 500 universe and cache-backed opportunity scanning."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

SP500_LIQUID_CORE = (
    "SPY", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA",
    "BRK-B", "JPM", "V", "UNH", "XOM", "LLY", "AVGO", "COST", "HD",
    "PG", "MA", "NFLX", "AMD", "CRM", "BA", "DIS", "INTC",
)

SP500_LIQUID_TOP15 = SP500_LIQUID_CORE[:15]

SP500_ALIASES: dict[str, tuple[str, ...]] = {
    "SPY": ("S&P 500", "S&P500", "SPX", "SPDR S&P 500", "Federal Reserve", "FOMC"),
    "AAPL": ("Apple", "iPhone", "Tim Cook", "App Store"),
    "MSFT": ("Microsoft", "Azure", "OpenAI", "Copilot", "Satya Nadella"),
    "NVDA": ("NVIDIA", "Jensen Huang", "CUDA", "GeForce"),
    "AMZN": ("Amazon", "Amazon.com", "AWS", "Amazon Web Services", "Prime", "Andy Jassy"),
    "GOOGL": ("Alphabet", "Google", "YouTube", "Waymo", "DeepMind", "GOOG"),
    "META": ("Meta", "Facebook", "Instagram", "Threads", "Mark Zuckerberg"),
    "TSLA": ("Tesla", "Elon Musk", "Cybertruck", "Full Self Driving"),
    "BRK-B": ("Berkshire Hathaway", "Berkshire Hathaway Class B", "Warren Buffett", "BRK.B"),
    "JPM": ("JPMorgan Chase", "JPMorgan", "JP Morgan", "Jamie Dimon"),
    "V": ("Visa", "Visa Inc"),
    "UNH": ("UnitedHealth", "United Healthcare", "Optum"),
    "XOM": ("ExxonMobil", "Exxon", "Mobil"),
    "LLY": ("Eli Lilly", "Lilly"),
    "AVGO": ("Broadcom", "VMware"),
    "COST": ("Costco", "Costco Wholesale"),
    "HD": ("Home Depot", "The Home Depot"),
    "PG": ("Procter & Gamble", "Procter and Gamble", "P&G"),
    "MA": ("Mastercard", "MasterCard"),
    "NFLX": ("Netflix",),
    "AMD": ("Advanced Micro Devices", "AMD"),
    "CRM": ("Salesforce", "Marc Benioff"),
    "BA": ("Boeing",),
    "DIS": ("Disney", "Walt Disney", "Disney+"),
    "INTC": ("Intel",),
}

_SYMBOL_ALIASES = {"BRK.B": "BRK-B", "GOOG": "GOOGL"}


def normalize_sp500_ticker(ticker: str) -> str:
    symbol = ticker.strip().upper()
    return _SYMBOL_ALIASES.get(symbol, symbol)


def is_sp500_ticker(ticker: str) -> bool:
    return normalize_sp500_ticker(ticker) in SP500_ALIASES


def open_market_rows(markets: list[dict], as_of_timestamp: str) -> list[dict]:
    """Keep cached markets that were still open at the supplied point in time."""
    cutoff = _parse_timestamp(as_of_timestamp)
    open_rows = []
    for market in markets:
        metadata = market.get("metadata") or {}
        closed = market.get("closed", metadata.get("closed", False))
        disputed = market.get("is_disputed", metadata.get("is_disputed", False))
        if _is_truthy(closed) or _is_truthy(disputed):
            continue
        end_date = market.get("end_date") or metadata.get("end_date")
        if end_date:
            try:
                if _parse_timestamp(str(end_date)) <= cutoff:
                    continue
            except ValueError:
                continue
        open_rows.append(market)
    return open_rows


class SP500OpportunityScanner:
    """Build a sorted S&P 500 opportunity table from a cache-only discovery engine."""

    def scan(
        self,
        discovery: Any,
        tickers: Sequence[str] = SP500_LIQUID_CORE,
        as_of_timestamp: str | None = None,
    ) -> list[dict]:
        as_of = as_of_timestamp or datetime.now(timezone.utc).isoformat()
        rows = []
        for requested_ticker in tickers:
            ticker = normalize_sp500_ticker(requested_ticker)
            if not is_sp500_ticker(ticker):
                raise ValueError(f"{requested_ticker!r} ist nicht Teil der S&P 500 Core-Liste.")
            signal = discovery.get_ticker_signal(ticker, as_of_date=as_of)
            markets = open_market_rows(signal.get("matched_markets", []), as_of)
            total_weight = sum(float(market.get("weight") or 0.0) for market in markets)
            score = (
                sum(float(market.get("contribution") or 0.0) for market in markets)
                / total_weight
                if total_weight else 0.0
            )
            top_market = max(
                markets,
                key=lambda market: abs(float(market.get("contribution") or 0.0)),
                default=None,
            )
            setup = (
                "Bullish / Call" if score >= 0.15
                else "Bearish / Put" if score <= -0.15
                else "Kein klares Setup"
            )
            rows.append({
                "ticker": ticker,
                "found_markets": len(markets),
                "score": score,
                "top_event": top_market.get("question", "") if top_market else "",
                "recommended_setup": setup,
            })
        return sorted(
            rows,
            key=lambda row: (
                row["found_markets"] > 0,
                abs(row["score"]),
                row["found_markets"],
            ),
            reverse=True,
        )


def _parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _is_truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "1", "yes"}
    return bool(value)
