"""Fetch and cache prediction-market data for an event backtest request."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient
from strategy_layer.entity_resolver import TickerEntityResolver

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

        history = market.pop("history")
        self.store.save_prediction_markets([market])
        self.store.save_prediction_history(history)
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
            raise ValueError(
                "Der Polymarket-Markt hat keine handelbaren Outcome-Token."
            )
        outcomes = [str(value).casefold() for value in metadata.get("outcomes", [])]
        yes_index = next(
            (
                index for index, outcome in enumerate(outcomes)
                if outcome in {"yes", "ja"}
            ),
            0,
        )
        if yes_index >= len(token_ids):
            raise ValueError(
                "Outcome-Labels und Polymarket-Token stimmen nicht überein."
            )
        history = self.polymarket_client.fetch_probability_history(
            str(token_ids[yes_index]),
            start_timestamp=int(start.timestamp()),
            end_timestamp=int(end.timestamp()),
            market_id=market["market_id"],
        )
        fetch_trades = getattr(self.polymarket_client, "fetch_trades", None)
        if callable(fetch_trades):
            trades = fetch_trades(
                market["market_id"],
                start_timestamp=int(start.timestamp()),
                end_timestamp=int(end.timestamp()),
            )
            for snapshot in history:
                weighted = self.calculate_whale_weighted_prob(
                    trades, as_of_timestamp=snapshot["timestamp"]
                )
                snapshot["smart_money_prob"] = weighted["smart_money_prob"]
                snapshot["whale_concentration_ratio"] = weighted[
                    "whale_concentration_ratio"
                ]
            if history:
                market["smart_money_prob"] = history[-1].get("smart_money_prob")
        return self._with_history(market, history)

    def _load_kalshi(
        self, ticker: str, start: datetime, end: datetime
    ) -> dict:
        markets = self.kalshi_client.fetch_markets(
            status=None, ticker=ticker, limit=10
        )
        market = next(
            (
                item for item in markets
                if item["market_id"].casefold() == ticker.casefold()
            ),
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
        ticker = TickerEntityResolver(
            metadata_fetcher=lambda _: {}
        ).map_market_question(
            market["question"]
        )
        if not market.get("ticker_mapping") and ticker:
            market["ticker_mapping"] = {"ticker": ticker}
        market["history"] = history
        return market

    @staticmethod
    def calculate_whale_weighted_prob(
        trades_or_book: list[dict] | dict,
        whale_threshold_usd: float = 1_000.0,
        *,
        as_of_timestamp: str | None = None,
    ) -> dict[str, float | None]:
        if not math.isfinite(whale_threshold_usd) or whale_threshold_usd < 0:
            raise ValueError("whale_threshold_usd darf nicht negativ sein.")
        cutoff = None
        if as_of_timestamp is not None:
            cutoff = PredictionMarketDataService._timestamp(as_of_timestamp)

        payload = trades_or_book
        parent_timestamp = (
            payload.get("as_of_timestamp") if isinstance(payload, dict) else None
        )
        if isinstance(payload, dict):
            entries = payload.get("trades") or payload.get("orders")
            if entries is None:
                entries = [
                    *payload.get("bids", []),
                    *payload.get("asks", []),
                ]
        else:
            entries = payload
        if not isinstance(entries, list):
            entries = []

        observations: list[tuple[float, float]] = []
        for entry in entries:
            if isinstance(entry, dict):
                timestamp = (
                    entry.get("timestamp") or entry.get("createdAt")
                    or entry.get("time") or parent_timestamp
                )
                price = entry.get("price", entry.get("p"))
                size = entry.get("size", entry.get("amount"))
                usd_value = (
                    entry.get("usd_size") or entry.get("notional")
                    or entry.get("amount_usd") or entry.get("volume")
                )
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                timestamp = parent_timestamp
                price, size = entry[0], entry[1]
                usd_value = None
            else:
                continue
            if cutoff is not None:
                if timestamp is None:
                    continue
                try:
                    if PredictionMarketDataService._timestamp(str(timestamp)) > cutoff:
                        continue
                except ValueError:
                    continue
            try:
                price = float(price)
                usd = float(usd_value) if usd_value is not None else None
                size = (
                    float(size) if size is not None
                    else (usd / price if usd is not None and price > 0 else 0.0)
                )
                if usd is None:
                    usd = size * price
            except (TypeError, ValueError):
                continue
            if not 0 <= price <= 1 or size < 0 or usd < 0 or not math.isfinite(usd):
                continue
            if usd > 0:
                observations.append((price, usd))

        total_volume = sum(volume for _, volume in observations)
        whale_volume = sum(
            volume for _, volume in observations if volume >= whale_threshold_usd
        )
        raw_prob = (
            sum(price * volume for price, volume in observations) / total_volume
            if total_volume else None
        )
        whale_prob = (
            sum(
                price * volume for price, volume in observations
                if volume >= whale_threshold_usd
            ) / whale_volume
            if whale_volume else raw_prob
        )
        return {
            "raw_prob": raw_prob,
            "smart_money_prob": whale_prob,
            "whale_concentration_ratio": (
                whale_volume / total_volume if total_volume else 0.0
            ),
        }

    @staticmethod
    def _timestamp(value: str):
        from datetime import datetime, timezone

        if value.isdigit():
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Zeitangaben müssen ISO-8601 sein.") from exc
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return timestamp.astimezone(timezone.utc)
