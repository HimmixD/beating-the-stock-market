"""Public Kalshi market-data API client."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pit_layer.clients.public_market_client import PublicMarketClient


class KalshiClient:
    def __init__(self, *, session=None, **transport_options: Any) -> None:
        self.http = PublicMarketClient(
            "https://api.elections.kalshi.com/trade-api/v2",
            session=session,
            **transport_options,
        )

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
        payload = self.http._get_json("/markets", params=params)
        markets = payload.get("markets") if isinstance(payload, dict) else None
        if not isinstance(markets, list):
            raise ValueError("Unerwartete Kalshi-Marktantwort.")
        return [self._normalize_market(market) for market in markets]

    def fetch_all_markets(
        self, include_closed: bool = True, *, page_size: int = 1000
    ) -> list[dict]:
        if page_size <= 0:
            raise ValueError("page_size muss positiv sein.")
        statuses = ("open", "closed", "settled") if include_closed else ("open",)
        markets: dict[tuple[str, str], dict] = {}
        for status in statuses:
            cursor = None
            while True:
                params: dict[str, Any] = {"limit": page_size, "status": status}
                if cursor:
                    params["cursor"] = cursor
                payload = self.http._get_json("/markets", params=params)
                page = payload.get("markets") if isinstance(payload, dict) else None
                if not isinstance(page, list):
                    raise ValueError("Unerwartete Kalshi-Marktantwort.")
                normalized = [self._normalize_market(item) for item in page]
                for market in normalized:
                    markets[(market["source"], market["market_id"])] = market
                cursor = payload.get("cursor")
                if not cursor or not page:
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
        payload = self.http._get_json(
            f"/markets/{market_ticker}/candlesticks",
            params={
                "start_ts": start_timestamp,
                "end_ts": end_timestamp,
                "period_interval": period_interval,
            },
        )
        candles = payload.get("candlesticks") if isinstance(payload, dict) else None
        if not isinstance(candles, list):
            raise ValueError("Unerwartete Kalshi-Kurschronik.")
        rows = []
        for item in candles:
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
            timestamp = datetime.fromtimestamp(
                int(item["end_period_ts"]), tz=timezone.utc
            ).isoformat()
            rows.append({
                "market_id": market_ticker,
                "source": "kalshi",
                "timestamp": timestamp,
                "probability": probability,
                "volume": item.get("volume"),
            })
        return rows
