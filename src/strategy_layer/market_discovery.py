"""Ticker-centered live discovery and strict PIT signal aggregation."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient
from strategy_layer.entity_resolver import TickerEntityResolver
from strategy_layer.polarity_classifier import MarketPolarityClassifier

logger = logging.getLogger(__name__)


class TickerMarketDiscoveryEngine:
    def __init__(
        self,
        store: SQLiteStore,
        *,
        polymarket_client: Any | None = None,
        kalshi_client: Any | None = None,
        entity_resolver: TickerEntityResolver | None = None,
        polarity_classifier: MarketPolarityClassifier | None = None,
    ) -> None:
        self.store = store
        self.polymarket_client = polymarket_client or PolymarketClient()
        self.kalshi_client = kalshi_client or KalshiClient()
        self.entity_resolver = entity_resolver or TickerEntityResolver()
        self.polarity_classifier = polarity_classifier or MarketPolarityClassifier()

    def get_ticker_signal(
        self, ticker: str, as_of_date: str | None = None
    ) -> dict:
        symbol = ticker.strip().upper()
        if not symbol:
            raise ValueError("Ticker darf nicht leer sein.")
        if as_of_date is None:
            return self._get_live_signal(symbol)
        timestamp = self.store._normalize_timestamp(as_of_date)
        return self._aggregate(
            symbol,
            self.store.get_ticker_markets_pit(symbol, timestamp),
            timestamp,
            mode="pit",
        )

    def _get_live_signal(self, ticker: str) -> dict:
        timestamp = datetime.now(timezone.utc).isoformat()
        discovered: list[dict] = []
        for client in (self.polymarket_client, self.kalshi_client):
            discovered.extend(client.fetch_all_markets(include_closed=False))

        candidates: list[dict] = []
        market_records: list[dict] = []
        history_records: list[dict] = []
        for market in discovered:
            market_records.append(market)
            entity = self.entity_resolver.match_market(ticker, market["question"])
            if entity is None:
                continue
            classification = self.polarity_classifier.classify(
                market["question"], entity.relation
            )
            market_id = market["market_id"]
            self.store.save_ticker_market_link(
                ticker,
                market_id,
                entity.relation,
                classification["polarity"],
                classification["confidence"],
                entity.base_weight,
                source=market["source"],
            )
            probability = self._current_probability(market)
            if probability is None:
                continue
            history_records.append({
                "market_id": market_id,
                "source": market["source"],
                "timestamp": timestamp,
                "probability": probability,
                "volume": market.get("volume"),
            })
            candidates.append({
                **market,
                "relation": entity.relation,
                "polarity": classification["polarity"],
                "confidence": classification["confidence"],
                "base_weight": entity.base_weight,
                "probability": probability,
                "probability_timestamp": timestamp,
                "history_volume": market.get("volume"),
            })
        if market_records:
            self.store.save_prediction_markets(market_records)
        if history_records:
            self.store.save_prediction_history(history_records)
        return self._aggregate(ticker, candidates, timestamp, mode="live")

    def refresh_ticker_history(
        self, ticker: str, start_timestamp: str, end_timestamp: str
    ) -> int:
        """Discover matching active and settled markets and cache daily histories."""
        symbol = ticker.strip().upper()
        if not symbol:
            raise ValueError("Ticker darf nicht leer sein.")
        start = self.store._normalize_timestamp(start_timestamp)
        end = self.store._normalize_timestamp(end_timestamp)
        if start >= end:
            raise ValueError("Startzeitpunkt muss vor dem Endzeitpunkt liegen.")

        clients = {
            "polymarket": self.polymarket_client,
            "kalshi": self.kalshi_client,
        }
        markets = [
            market
            for client in clients.values()
            for market in client.fetch_all_markets(include_closed=True)
        ]
        matching = []
        for market in markets:
            created_at = market.get("created_at")
            if not created_at:
                continue
            created = self.store._normalize_timestamp(str(created_at))
            if created > end:
                continue
            entity = self.entity_resolver.match_market(symbol, market["question"])
            if entity is None:
                continue
            classification = self.polarity_classifier.classify(
                market["question"], entity.relation
            )
            self.store.save_ticker_market_link(
                symbol,
                market["market_id"],
                entity.relation,
                classification["polarity"],
                classification["confidence"],
                entity.base_weight,
                source=market["source"],
            )
            matching.append((market, created))

        self.store.save_prediction_markets(markets)
        histories = []
        start_epoch = int(datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp())
        end_epoch = int(datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp())
        for market, created in matching:
            history_start = max(
                start_epoch,
                int(datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()),
            )
            if history_start >= end_epoch:
                continue
            source = market["source"]
            if source == "polymarket":
                token_ids = market.get("clob_token_ids") or []
                outcomes = [
                    str(value).casefold()
                    for value in (market.get("metadata") or {}).get("outcomes", [])
                ]
                yes_index = next(
                    (i for i, outcome in enumerate(outcomes) if outcome in {"yes", "ja"}),
                    0,
                )
                if yes_index >= len(token_ids):
                    logger.warning(
                        "Skipping Polymarket market %s without YES token", market["market_id"]
                    )
                    continue
                rows = clients[source].fetch_probability_history(
                    str(token_ids[yes_index]),
                    start_timestamp=history_start,
                    end_timestamp=end_epoch,
                    fidelity=1440,
                    market_id=market["market_id"],
                )
            elif source == "kalshi":
                rows = clients[source].fetch_probability_history(
                    market["market_id"],
                    start_timestamp=history_start,
                    end_timestamp=end_epoch,
                    period_interval=1440,
                )
            else:
                raise ValueError(f"Unbekannte Prediction-Market-Quelle: {source}")
            histories.extend(rows)
        if histories:
            self.store.save_prediction_history(histories)
        return len(histories)

    @staticmethod
    def _current_probability(market: dict) -> float | None:
        prices = market.get("outcome_prices") or []
        metadata = market.get("metadata") or {}
        outcomes = [str(item).casefold() for item in metadata.get("outcomes", [])]
        yes_index = next(
            (index for index, value in enumerate(outcomes) if value in {"yes", "ja"}),
            0,
        )
        if len(prices) > yes_index:
            probability = float(prices[yes_index])
        else:
            probability = metadata.get("probability")
            if probability is None:
                return None
            probability = float(probability)
        if not 0 <= probability <= 1:
            raise ValueError(f"Wahrscheinlichkeit außerhalb [0, 1]: {probability}")
        return probability

    @staticmethod
    def _aggregate(
        ticker: str,
        markets: list[dict],
        as_of_date: str,
        *,
        mode: str,
    ) -> dict:
        matched = []
        weighted_score = 0.0
        total_weight = 0.0
        for market in markets:
            probability = float(market["probability"])
            polarity = float(market["polarity"])
            confidence = float(market["confidence"])
            volume = max(float(market.get("history_volume") or 0.0), 100.0)
            weight = float(market["base_weight"]) * confidence * math.log1p(volume)
            score = (2 * probability - 1) * polarity
            contribution = score * weight
            weighted_score += contribution
            total_weight += weight
            matched.append({
                "source": market["source"],
                "market_id": market["market_id"],
                "slug": market.get("slug"),
                "question": market["question"],
                "relation": market["relation"],
                "polarity": polarity,
                "polarity_label": (
                    "Bullish" if polarity > 0 else "Bearish" if polarity < 0 else "Neutral"
                ),
                "probability": probability,
                "probability_timestamp": market.get("probability_timestamp"),
                "volume": float(market.get("history_volume") or 0.0),
                "confidence": confidence,
                "weight": weight,
                "contribution": contribution,
                "weight_share": weight / total_weight if total_weight else 0.0,
            })
        # Weight shares are filled after total weight is known.
        if total_weight:
            for row in matched:
                row["weight_share"] = row["weight"] / total_weight
        return {
            "ticker": ticker,
            "as_of_date": as_of_date,
            "mode": mode,
            "aggregate_score": weighted_score / total_weight if total_weight else 0.0,
            "matched_markets": matched,
        }
