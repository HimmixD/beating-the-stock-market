"""Preload SEC facts and bounded current prediction markets for the liquid S&P 500 sample."""

from __future__ import annotations

import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.sec_client import SecClient
from pit_layer.providers.sec_provider import SecProvider
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.sp500_universe import SP500_LIQUID_TOP15, SP500OpportunityScanner


def main() -> int:
    store = SQLiteStore()
    try:
        sec_provider = SecProvider(store, SecClient())
    except ValueError as exc:
        print(f"SEC-Preloader kann nicht starten: {exc}", file=sys.stderr)
        return 1

    failed_tickers = []
    for index, ticker in enumerate(SP500_LIQUID_TOP15):
        try:
            facts_added = sec_provider.fetch_and_cache(ticker)
            print(f"{ticker}: {facts_added} SEC-Facts geladen")
        except (ConnectionError, OSError, sqlite3.Error, TypeError, ValueError) as exc:
            failed_tickers.append(ticker)
            print(f"{ticker}: SEC-Preload fehlgeschlagen: {exc}", file=sys.stderr)
        if index + 1 < len(SP500_LIQUID_TOP15):
            time.sleep(0.15)

    discovery = TickerMarketDiscoveryEngine(store)
    try:
        result = discovery.sync_live_markets(SP500_LIQUID_TOP15)
        print(
            f"Prediction-Market-Sync: {result['markets_seen']} Märkte geprüft, "
            f"{result['markets_cached']} watchlist-relevante Märkte gecacht."
        )
    except (ConnectionError, OSError, sqlite3.Error, TypeError, ValueError) as exc:
        print(f"Prediction-Market-Sync fehlgeschlagen: {exc}", file=sys.stderr)
        failed_tickers.extend(SP500_LIQUID_TOP15)

    now = datetime.now(timezone.utc).isoformat()
    market_counts = {
        row["ticker"]: row["found_markets"]
        for row in SP500OpportunityScanner().scan(
            discovery, SP500_LIQUID_TOP15, as_of_timestamp=now
        )
    }
    print()
    print(f"{'Ticker':<8} {'SEC-Facts':>12} {'Prediction Markets':>20}")
    print("-" * 42)
    for ticker in SP500_LIQUID_TOP15:
        print(
            f"{ticker:<8} {store.get_financial_fact_count(ticker):>12} "
            f"{market_counts.get(ticker, 0):>20}"
        )
    return 1 if failed_tickers else 0


if __name__ == "__main__":
    raise SystemExit(main())
