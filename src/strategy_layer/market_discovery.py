"""Ticker-centered live discovery and strict PIT signal aggregation."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient
from strategy_layer.entity_resolver import TickerEntityResolver
from strategy_layer.polarity_classifier import MarketPolarityClassifier
from strategy_layer.sp500_universe import (
    SP500_LIQUID_CORE,
    is_sp500_ticker,
    normalize_sp500_ticker,
)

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
        self.polymarket_client = polymarket_client or PolymarketClient(
            timeout=8, max_retries=2
        )
        self.kalshi_client = kalshi_client or KalshiClient(
            timeout=8, max_retries=2
        )
        self.entity_resolver = entity_resolver or TickerEntityResolver(known_only=True)
        self.polarity_classifier = polarity_classifier or MarketPolarityClassifier(
            enable_ollama_fallback=False
        )

    def get_ticker_signal(
        self,
        ticker: str,
        as_of_date: str | None = None,
        *,
        direct_weight: float = 1.0,
        indirect_weight: float = 1.0,
        min_volume: float = 0.0,
        confidence_factor: float = 1.0,
    ) -> dict:
        options = (direct_weight, indirect_weight, min_volume, confidence_factor)
        if not all(math.isfinite(value) for value in options):
            raise ValueError("Discovery-Parameter müssen endlich sein.")
        if min(direct_weight, indirect_weight, min_volume, confidence_factor) < 0:
            raise ValueError("Discovery-Parameter dürfen nicht negativ sein.")
        symbol = normalize_sp500_ticker(ticker)
        if not symbol:
            raise ValueError("Ticker darf nicht leer sein.")
        if not is_sp500_ticker(symbol):
            raise ValueError(f"{symbol} ist nicht Teil der S&P 500 Core-Liste.")
        timestamp = self.store._normalize_timestamp(
            as_of_date or datetime.now(timezone.utc).isoformat()
        )
        return self._aggregate(
            symbol,
            self.store.get_ticker_markets_pit(symbol, timestamp),
            timestamp,
            mode="pit" if as_of_date else "cache",
            direct_weight=direct_weight,
            indirect_weight=indirect_weight,
            min_volume=min_volume,
            confidence_factor=confidence_factor,
        )

    def sync_live_markets(
        self,
        tickers: tuple[str, ...] = SP500_LIQUID_CORE,
        *,
        progress_callback: Callable[[int, int, str, int], None] | None = None,
    ) -> dict:
        """Fetch bounded live pages once, then cache only markets matching the watchlist."""
        symbols = tuple(dict.fromkeys(normalize_sp500_ticker(t) for t in tickers))
        invalid = [symbol for symbol in symbols if not is_sp500_ticker(symbol)]
        if invalid:
            raise ValueError(f"Nicht unterstützte S&P 500 Ticker: {', '.join(invalid)}")
        timestamp = datetime.now(timezone.utc).isoformat()
        clients = (
            ("polymarket", self.polymarket_client),
            ("kalshi", self.kalshi_client),
        )
        fetched: dict[str, list[dict]] = {}
        for index, (source, client) in enumerate(clients, start=1):
            self._report_progress(
                progress_callback, index - 1, len(clients),
                f"{source.title()}-Märkte werden geladen", 0,
            )
            markets = client.fetch_all_markets(include_closed=False)
            if source == "polymarket":
                hygiene_filter = getattr(client, "filter_valid_markets", None)
                if callable(hygiene_filter):
                    markets = hygiene_filter(markets)
            fetched[source] = markets
            self._report_progress(
                progress_callback, index, len(clients),
                f"{source.title()}: {len(markets)} Märkte geladen", 0,
            )

        all_markets = [
            market for source_markets in fetched.values()
            for market in source_markets
        ]
        total = len(clients) + len(all_markets)
        self._report_progress(
            progress_callback, len(clients), total,
            f"{len(all_markets)} Märkte geladen; Watchlist-Zuordnung läuft", 0,
        )
        market_records: dict[tuple[str, str], dict] = {}
        history_records: dict[tuple[str, str], dict] = {}
        matched_counts = {symbol: 0 for symbol in symbols}
        seen_links: set[tuple[str, str, str]] = set()
        for index, market in enumerate(all_markets, start=1):
            source = str(market.get("source") or "")
            market_id = str(market.get("market_id") or "")
            if not source or not market_id or not market.get("question"):
                logger.warning("Skipping malformed market without identity/question")
                continue
            if source == "polymarket" and PolymarketClient._has_active_dispute(market):
                continue
            matched = False
            for symbol in symbols:
                search_text = " ".join(
                    (str(market["question"]), str(market.get("slug") or ""))
                )
                entity = self.entity_resolver.match_market(
                    symbol, search_text
                )
                if entity is None:
                    continue
                matched = True
                link_key = (symbol, source, market_id)
                if link_key in seen_links:
                    continue
                seen_links.add(link_key)
                classification = self.polarity_classifier.classify(
                    str(market["question"]), entity.relation
                )
                self.store.save_ticker_market_link(
                    symbol,
                    market_id,
                    entity.relation,
                    classification["polarity"],
                    classification["confidence"],
                    entity.base_weight,
                    source=source,
                )
                matched_counts[symbol] += 1
            if matched:
                market_records[(source, market_id)] = market
                probability = self._current_probability(market)
                if probability is not None:
                    history_records[(source, market_id)] = {
                        "market_id": market_id,
                        "source": source,
                        "timestamp": timestamp,
                        "probability": probability,
                        "volume": market.get("volume"),
                        "smart_money_prob": market.get("smart_money_prob"),
                        "liquidity": market.get("liquidity"),
                        "is_disputed": market.get("is_disputed"),
                    }
            if index % 10 == 0 or index == len(all_markets):
                self._report_progress(
                    progress_callback,
                    len(clients) + index,
                    total,
                    f"Watchlist-Zuordnung: {index}/{len(all_markets)} Märkte",
                    len(market_records),
                )
        self._report_progress(
            progress_callback, total, total, "Watchlist-Zuordnung abgeschlossen",
            len(market_records),
        )

        if market_records:
            self.store.save_prediction_markets(list(market_records.values()))
        if history_records:
            self.store.save_prediction_history(list(history_records.values()))
        for source, markets in fetched.items():
            self.store.record_market_sync(source, timestamp, len(markets))
        for symbol, count in matched_counts.items():
            if count == 0:
                keywords = [entity.term for entity in self.entity_resolver.resolve(symbol)]
                logger.warning(
                    "No prediction markets found for %s; tested keywords: %s",
                    symbol, ", ".join(keywords),
                )
        return {
            "synced_at": timestamp,
            "markets_seen": sum(len(markets) for markets in fetched.values()),
            "markets_cached": len(market_records),
            "snapshots_cached": len(history_records),
            "matches_by_ticker": matched_counts,
        }

    @staticmethod
    def _report_progress(
        callback: Callable[[int, int, str, int], None] | None,
        completed: int,
        total: int,
        message: str,
        found: int,
    ) -> None:
        if callback is not None:
            callback(completed, max(total, 1), message, found)

    def refresh_ticker_history(
        self,
        ticker: str,
        start_timestamp: str,
        end_timestamp: str,
        *,
        max_history_markets: int = 10,
        progress_callback: Callable[[int, int, str, int], None] | None = None,
    ) -> int:
        """Discover matching active and settled markets and cache daily histories."""
        symbol = normalize_sp500_ticker(ticker)
        if not symbol:
            raise ValueError("Ticker darf nicht leer sein.")
        if not is_sp500_ticker(symbol):
            raise ValueError(f"{symbol} ist nicht Teil der S&P 500 Core-Liste.")
        if max_history_markets <= 0:
            raise ValueError("max_history_markets muss positiv sein.")
        start = self.store._normalize_timestamp(start_timestamp)
        end = self.store._normalize_timestamp(end_timestamp)
        if start >= end:
            raise ValueError("Startzeitpunkt muss vor dem Endzeitpunkt liegen.")

        clients = {
            "polymarket": self.polymarket_client,
            "kalshi": self.kalshi_client,
        }
        markets = []
        for source, client in clients.items():
            discovered = client.fetch_all_markets(include_closed=True)
            if source == "polymarket":
                hygiene_filter = getattr(client, "filter_valid_markets", None)
                if callable(hygiene_filter):
                    discovered = hygiene_filter(discovered, min_volume_usd=0.0)
            markets.extend(discovered)
        matching = []
        for market in markets:
            created_at = market.get("created_at")
            if not created_at:
                continue
            created = self.store._normalize_timestamp(str(created_at))
            if created > end:
                continue
            search_text = " ".join(
                (str(market["question"]), str(market.get("slug") or ""))
            )
            entity = self.entity_resolver.match_market(symbol, search_text)
            if entity is None:
                continue
            classification = self.polarity_classifier.classify(
                market["question"], entity.relation
            )
            matching.append((market, created, entity, classification))
        history_targets = matching[:min(max_history_markets, 10)]
        if len(history_targets) < len(matching):
            logger.warning(
                "Ticker history fetch capped at %s markets for %s",
                len(history_targets),
                symbol,
            )
        self.store.save_prediction_markets(
            [market for market, _, _, _ in history_targets]
        )
        for market, _, entity, classification in history_targets:
            self.store.save_ticker_market_link(
                symbol,
                market["market_id"],
                entity.relation,
                classification["polarity"],
                classification["confidence"],
                entity.base_weight,
                source=market["source"],
            )
        histories = []
        start_epoch = int(datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp())
        end_epoch = int(datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp())
        history_total = len(history_targets)
        if progress_callback:
            self._report_progress(
                progress_callback, 0, max(history_total, 1),
                "Historische Markt-Snapshots werden geladen", 0,
            )
        for index, (market, created, _, _) in enumerate(history_targets, start=1):
            history_start = max(
                start_epoch,
                int(datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()),
            )
            if history_start >= end_epoch:
                self._report_progress(
                    progress_callback, index, history_total,
                    f"Übersprungen: {market['market_id']}", len(histories),
                )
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
            self._report_progress(
                progress_callback,
                index,
                history_total,
                f"Historie: {market['market_id']}",
                len(histories),
            )
        self._report_progress(
            progress_callback,
            history_total,
            max(history_total, 1),
            "Historische Markt-Snapshots abgeschlossen",
            len(histories),
        )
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
        direct_weight: float = 1.0,
        indirect_weight: float = 1.0,
        min_volume: float = 0.0,
        confidence_factor: float = 1.0,
    ) -> dict:
        matched = []
        weighted_score = 0.0
        total_weight = 0.0
        for market in markets:
            volume = max(float(market.get("history_volume") or 0.0), 0.0)
            if volume < min_volume:
                continue
            probability = float(market["probability"])
            polarity = float(market["polarity"])
            confidence = min(
                1.0, float(market["confidence"]) * confidence_factor
            )
            metadata = market.get("metadata") or {}
            relation_weight = (
                direct_weight
                if market["relation"] in {"direct", "subsidiary"}
                else indirect_weight
            )
            weight = (
                float(market["base_weight"])
                * relation_weight
                * confidence
                * math.log1p(max(volume, 100.0))
            )
            score = (2 * probability - 1) * polarity
            contribution = score * weight
            weighted_score += contribution
            total_weight += weight
            matched.append({
                "source": market["source"],
                "market_id": market["market_id"],
                "slug": market.get("slug"),
                "question": market["question"],
                "end_date": market.get("end_date"),
                "closed": market.get("closed", metadata.get("closed", False)),
                "is_disputed": market.get(
                    "is_disputed", metadata.get("is_disputed", False)
                ),
                "relation": market["relation"],
                "polarity": polarity,
                "polarity_label": (
                    "Bullish" if polarity > 0 else "Bearish" if polarity < 0 else "Neutral"
                ),
                "probability": probability,
                "smart_money_prob": market.get("smart_money_prob"),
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
