"""Fetch and cache prediction-market data for an event backtest request."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient
from strategy_layer.event_mapper import EventMapper

MarketSource = Literal["polymarket", "kalshi"]


class PredictionMarketDataService:
    def __init__(
        self,
        store: SQLiteStore,
        *,
        polymarket_client: Any | None = None,
        kalshi_client: Any | None = None,
    ) -> None:
        self.store = store
        self.polymarket_client = polymarket_client or PolymarketClient()
        self.kalshi_client = kalshi_client or KalshiClient()

    def load_market_history(
        self,
        source: MarketSource,
        identifier: str,
        start_date: date,
        end_date: date,
    ) -> dict:
        identifier = identifier.strip()
        if not identifier:
            raise ValueError("Gib einen Polymarket-Slug oder Kalshi-Ticker ein.")
        if start_date >= end_date:
            raise ValueError("Startdatum muss vor dem Enddatum liegen.")
        start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
        end = datetime.combine(
            end_date + timedelta(days=1), time.min, tzinfo=timezone.utc
        )

        if source == "polymarket":
            market = self._load_polymarket(identifier, start, end)
        elif source == "kalshi":
            market = self._load_kalshi(identifier, start, end)
        else:
            raise ValueError(f"Unbekannte Prediction-Market-Quelle: {source}")

        self.store.save_prediction_markets([market])
        self.store.save_prediction_history(market.pop("history"))
        return market

    def _load_polymarket(
        self, slug: str, start: datetime, end: datetime
    ) -> dict:
        markets = self.polymarket_client.fetch_markets(
            active=None, closed=None, slug=slug, limit=10
        )
        if not markets:
            raise ValueError(f"Kein Polymarket-Markt mit Slug '{slug}' gefunden.")
        market = markets[0]
        metadata = market["metadata"]
        token_ids = metadata.get("clob_token_ids", [])
        if not token_ids:
            raise ValueError("Der Polymarket-Markt hat keine handelbaren Outcome-Token.")
        outcomes = [str(value).casefold() for value in metadata.get("outcomes", [])]
        yes_index = next(
            (index for index, outcome in enumerate(outcomes) if outcome in {"yes", "ja"}),
            0,
        )
        if yes_index >= len(token_ids):
            raise ValueError("Outcome-Labels und Polymarket-Token stimmen nicht überein.")
        history = self.polymarket_client.fetch_probability_history(
            str(token_ids[yes_index]),
            start_timestamp=int(start.timestamp()),
            end_timestamp=int(end.timestamp()),
            market_id=market["market_id"],
        )
        return self._with_history(market, history)

    def _load_kalshi(
        self, ticker: str, start: datetime, end: datetime
    ) -> dict:
        markets = self.kalshi_client.fetch_markets(
            status=None, ticker=ticker, limit=10
        )
        market = next(
            (item for item in markets if item["market_id"].casefold() == ticker.casefold()),
            None,
        )
        if market is None:
            raise ValueError(f"Kein Kalshi-Markt mit Ticker '{ticker}' gefunden.")
        history = self.kalshi_client.fetch_probability_history(
            market["market_id"],
            start_timestamp=int(start.timestamp()),
            end_timestamp=int(end.timestamp()),
            period_interval=1440,
        )
        return self._with_history(market, history)

    @staticmethod
    def _with_history(market: dict, history: list[dict]) -> dict:
        if not history:
            raise ValueError(
                f"Für Markt '{market['market_id']}' sind im Zeitraum keine "
                "historischen Wahrscheinlichkeiten verfügbar."
            )
        market = dict(market)
        mapping = EventMapper().map_question(market["question"])
        if not market.get("ticker_mapping") and mapping:
            market["ticker_mapping"] = {"ticker": mapping.ticker}
        market["history"] = history
        return market
