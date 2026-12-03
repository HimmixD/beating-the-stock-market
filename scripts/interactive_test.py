"""Interactive historical test runner for cached prediction-market signals."""

from __future__ import annotations

import pandas as pd

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.price_client import PriceClient
from strategy_layer.backtesting.engine import EventBacktestResult, EventDrivenBacktestEngine
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine


def run_scenario(
    ticker: str,
    start_date: str,
    end_date: str,
    signal_options: dict,
    *,
    price_client=None,
    discovery_engine=None,
    prices: pd.DataFrame | None = None,
) -> EventBacktestResult:
    price_client = price_client or PriceClient()
    discovery_engine = discovery_engine or TickerMarketDiscoveryEngine(SQLiteStore())
    if prices is None:
        prices = price_client.fetch_historical_prices(
            ticker.upper(), start_date=start_date, end_date=end_date
        )
    if prices is None or prices.empty:
        raise ValueError(f"Keine Kursdaten für {ticker.upper()} im gewählten Zeitraum.")
    prices = prices.copy()
    prices.index = prices.index.tz_localize(None)
    return EventDrivenBacktestEngine().run_ticker(
        ticker.upper(),
        prices,
        discovery_engine,
        signal_options=signal_options,
    )


def _read_number(prompt: str, current: float) -> float:
    while True:
        answer = input(f"{prompt} [{current:g}]: ").strip()
        if not answer:
            return current
        try:
            value = float(answer)
        except ValueError:
            print("Bitte eine Zahl eingeben.")
            continue
        if value < 0:
            print("Der Wert darf nicht negativ sein.")
            continue
        return value


def main() -> None:
    ticker = input("Ticker [AAPL]: ").strip().upper() or "AAPL"
    start_date = input("Startdatum [2024-01-01]: ").strip() or "2024-01-01"
    end_date = input("Enddatum [2025-01-01]: ").strip() or "2025-01-01"
    discovery = TickerMarketDiscoveryEngine(SQLiteStore())
    refresh = input("Historische PM-Daten jetzt aktualisieren? [j/N]: ").strip().lower()
    if refresh in {"j", "ja", "y", "yes"}:
        discovery.refresh_ticker_history(
            ticker, start_date, end_date, max_history_markets=10
        )

    price_client = PriceClient()
    prices = price_client.fetch_historical_prices(
        ticker, start_date=start_date, end_date=end_date
    )
    if prices is None or prices.empty:
        raise ValueError(f"Keine Kursdaten für {ticker} im gewählten Zeitraum.")
    options = {
        "direct_weight": 1.0,
        "indirect_weight": 1.0,
        "min_volume": 0.0,
        "confidence_factor": 1.0,
    }
    while True:
        options["direct_weight"] = _read_number(
            "Gewicht direkter Signale", options["direct_weight"]
        )
        options["indirect_weight"] = _read_number(
            "Gewicht indirekter Signale", options["indirect_weight"]
        )
        options["min_volume"] = _read_number(
            "Mindestvolumen USD", options["min_volume"]
        )
        options["confidence_factor"] = _read_number(
            "Confidence-Faktor", options["confidence_factor"]
        )
        result = run_scenario(
            ticker,
            start_date,
            end_date,
            options,
            price_client=price_client,
            discovery_engine=discovery,
            prices=prices,
        )
        print(
            f"\n{ticker} | Rendite {result.metrics.total_return:.2%} | "
            f"Sharpe {result.metrics.sharpe_ratio:.2f} | "
            f"Max Drawdown {result.metrics.max_drawdown:.2%}"
        )
        if input("Parameter erneut anpassen? [j/N]: ").strip().lower() not in {
            "j", "ja", "y", "yes",
        }:
            break


if __name__ == "__main__":
    main()
