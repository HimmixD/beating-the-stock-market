"""Public Kalshi market-data API client."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import requests

from pit_layer.clients.public_market_client import PublicMarketClient

logger = logging.getLogger(__name__)


class KalshiClient:
    def __init__(self, *, session=None, **transport_options: Any) -> None:
        timeout = min(float(transport_options.pop("timeout", 8.0)), 8.0)
        transport_options["timeout"] = timeout
        self.http = PublicMarketClient(
            "https://api.elections.kalshi.com/trade-api/v2",
            session=session,
            **transport_options,
        )

    def _safe_json(self, path: str, params: dict[str, Any]) -> Any:
        try:
            return self.http._get_json(path, params=params)
        except (ConnectionError, OSError, requests.RequestException) as exc:
            logger.warning("Kalshi request failed for %s: %s", path, exc)
            return None

    def fetch_markets(
        self,
        *,
        status: str | None = None,
        series_ticker: str | None = None,
        ticker: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[dict]:
        if limit <= 0:
            raise ValueError("limit muss positiv sein.")
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        if series_ticker:
            params["series_ticker"] = series_ticker
        if ticker:
            params["tickers"] = ticker
        if cursor:
            params["cursor"] = cursor
        payload = self._safe_json("/markets", params)
        markets = payload.get("markets") if isinstance(payload, dict) else None
        if not isinstance(markets, list):
            logger.warning("Unexpected Kalshi markets response")
            return []
        normalized = []
        for market in markets:
            try:
                normalized.append(self._normalize_market(market))
            except (AttributeError, TypeError, ValueError, KeyError) as exc:
                logger.warning("Skipping malformed Kalshi market: %s", exc)
        return normalized

    def fetch_all_markets(
        self,
        include_closed: bool = True,
        *,
        page_size: int = 100,
        max_pages: int = 3,
    ) -> list[dict]:
        if page_size <= 0 or max_pages <= 0:
            raise ValueError("page_size und max_pages müssen positiv sein.")
        page_size = min(page_size, 100)
        pages_remaining = min(max_pages, 3)
        statuses = ("open", "closed", "settled") if include_closed else ("open",)
        markets: dict[tuple[str, str], dict] = {}
        for status in statuses:
            cursor = None
            seen_cursors: set[str] = set()
            while pages_remaining:
                params: dict[str, Any] = {"limit": page_size, "status": status}
                if cursor:
                    params["cursor"] = cursor
                payload = self._safe_json("/markets", params)
                pages_remaining -= 1
                page = payload.get("markets") if isinstance(payload, dict) else None
                if not isinstance(page, list):
                    logger.warning("Unexpected Kalshi markets response")
                    break
                for item in page:
                    try:
                        market = self._normalize_market(item)
                    except (AttributeError, TypeError, ValueError, KeyError) as exc:
                        logger.warning("Skipping malformed Kalshi market: %s", exc)
                        continue
                    markets[(market["source"], market["market_id"])] = market
                next_cursor = payload.get("cursor")
                if (
                    not next_cursor or not page
                    or str(next_cursor) in seen_cursors
                ):
                    break
                cursor = str(next_cursor)
                seen_cursors.add(cursor)
            if not pages_remaining:
                break
        return list(markets.values())

    @staticmethod
    def _normalize_market(market: dict) -> dict:
        ticker = market.get("ticker")
        if not ticker:
            raise ValueError("Kalshi-Markt hat keinen Ticker.")
        probability = market.get("last_price")
        if probability is not None:
            probability = float(probability) / 100.0
        volume = market.get("volume")
        return {
            "market_id": str(ticker),
            "source": "kalshi",
            "question": str(market.get("title") or market.get("subtitle") or ""),
            "slug": str(ticker),
            "created_at": market.get("created_time") or market.get("open_time"),
            "ticker_mapping": market.get("ticker_mapping"),
            "end_date": market.get("close_time") or market.get("expiration_time"),
            "volume": float(volume) if volume is not None else None,
            "outcome_prices": (
                [probability, 1.0 - probability] if probability is not None else []
            ),
            "clob_token_ids": [],
            "metadata": {
                "event_ticker": market.get("event_ticker"),
                "volume": volume,
                "probability": probability,
                "status": market.get("status"),
            },
        }

    def fetch_probability_history(
        self,
        market_ticker: str,
        *,
        start_timestamp: int,
        end_timestamp: int,
        period_interval: int = 1,
    ) -> list[dict]:
        if not market_ticker or start_timestamp >= end_timestamp or period_interval <= 0:
            raise ValueError("Marktticker und Zeitraum müssen gültig sein.")
        payload = self._safe_json(
            f"/markets/{market_ticker}/candlesticks",
            {
                "start_ts": start_timestamp,
                "end_ts": end_timestamp,
                "period_interval": period_interval,
            },
        )
        candles = payload.get("candlesticks") if isinstance(payload, dict) else None
        if not isinstance(candles, list):
            logger.warning("Unexpected Kalshi probability-history response")
            return []
        rows = []
        for item in candles:
            epoch = int(item["end_period_ts"])
            if epoch < start_timestamp or epoch > end_timestamp:
                continue
            cents = item.get("yes_price", {}).get("close")
            if cents is None:
                bid = item.get("yes_bid", {}).get("close")
                ask = item.get("yes_ask", {}).get("close")
                cents = (float(bid) + float(ask)) / 2 if bid is not None and ask is not None else None
            if cents is None:
                continue
            probability = float(cents) / 100.0
            if not 0 <= probability <= 1:
                raise ValueError("Kalshi-Wahrscheinlichkeit außerhalb [0, 1].")
            timestamp = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
            rows.append({
                "market_id": market_ticker,
                "source": "kalshi",
                "timestamp": timestamp,
                "probability": probability,
                "volume": item.get("volume"),
            })
        return rows
