"""Unauthenticated Polymarket Gamma and CLOB API client."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pit_layer.clients.public_market_client import PublicMarketClient


class PolymarketClient:
    def __init__(self, *, session=None, **transport_options: Any) -> None:
        self.gamma = PublicMarketClient(
            "https://gamma-api.polymarket.com",
            session=session,
            **transport_options,
        )
        self.clob = PublicMarketClient(
            "https://clob.polymarket.com",
            session=session,
            **transport_options,
        )

    @staticmethod
    def _list_value(value: Any) -> list:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return []
        return value if isinstance(value, list) else []

    def fetch_markets(
        self,
        *,
        active: bool | None = None,
        closed: bool | None = None,
        slug: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        if limit <= 0 or offset < 0:
            raise ValueError("limit muss positiv und offset darf nicht negativ sein.")
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if active is not None:
            params["active"] = str(active).lower()
        if closed is not None:
            params["closed"] = str(closed).lower()
        if slug:
            params["slug"] = slug
        payload = self.gamma._get_json("/markets", params=params)
        if not isinstance(payload, list):
            raise ValueError("Unerwartete Polymarket-Marktantwort.")
        return [self._normalize_market(item) for item in payload]

    def fetch_all_markets(
        self, include_closed: bool = True, *, page_size: int = 500
    ) -> list[dict]:
        if page_size <= 0:
            raise ValueError("page_size muss positiv sein.")
        markets: dict[tuple[str, str], dict] = {}
        closed_states = (False, True) if include_closed else (False,)
        for closed in closed_states:
            offset = 0
            while True:
                page = self.fetch_markets(
                    active=not closed, closed=closed,
                    limit=page_size, offset=offset,
                )
                for market in page:
                    markets[(market["source"], market["market_id"])] = market
                if len(page) < page_size:
                    break
                offset += page_size
        return list(markets.values())

    def fetch_events(self, *, active: bool | None = None, limit: int = 100) -> list:
        if limit <= 0:
            raise ValueError("limit muss positiv sein.")
        params: dict[str, Any] = {"limit": limit}
        if active is not None:
            params["active"] = str(active).lower()
        payload = self.gamma._get_json("/events", params=params)
        if not isinstance(payload, list):
            raise ValueError("Unerwartete Polymarket-Eventantwort.")
        return payload

    @classmethod
    def _normalize_market(cls, market: dict) -> dict:
        identifier = market.get("conditionId") or market.get("condition_id") or market.get("id")
        if not identifier:
            raise ValueError("Polymarket-Markt hat keine ID.")
        outcome_prices = cls._list_value(
            market.get("outcomePrices", market.get("outcome_prices"))
        )
        token_ids = cls._list_value(
            market.get("clobTokenIds", market.get("clob_token_ids"))
        )
        volume = market.get("volume")
        return {
            "market_id": str(identifier),
            "source": "polymarket",
            "question": str(market.get("question") or market.get("title") or ""),
            "slug": market.get("slug"),
            "created_at": (
                market.get("createdAt") or market.get("created_at")
                or market.get("startDate") or market.get("start_date")
            ),
            "ticker_mapping": market.get("ticker_mapping"),
            "end_date": market.get("endDateIso") or market.get("endDate") or market.get("end_date"),
            "volume": float(volume) if volume is not None else None,
            "outcome_prices": outcome_prices,
            "clob_token_ids": token_ids,
            "metadata": {
                "volume": volume,
                "outcome_prices": outcome_prices,
                "clob_token_ids": token_ids,
                "outcomes": cls._list_value(market.get("outcomes")),
                "raw_id": market.get("id"),
            },
        }

    def fetch_probability_history(
        self,
        token_id: str,
        *,
        start_timestamp: int | str | None = None,
        end_timestamp: int | str | None = None,
        fidelity: int = 1,
        market_id: str | None = None,
    ) -> list[dict]:
        if not token_id or fidelity <= 0:
            raise ValueError("token_id und fidelity müssen gültig sein.")
        params: dict[str, Any] = {"market": token_id, "fidelity": fidelity}
        if start_timestamp is not None:
            params["startTs"] = self._epoch_seconds(start_timestamp)
        if end_timestamp is not None:
            params["endTs"] = self._epoch_seconds(end_timestamp)
        payload = self.clob._get_json("/prices-history", params=params)
        history = payload.get("history") if isinstance(payload, dict) else None
        if not isinstance(history, list):
            raise ValueError("Unerwartete Polymarket-Preishistorie.")
        rows = []
        for item in history:
            probability = float(item["p"])
            if not 0 <= probability <= 1:
                raise ValueError("Polymarket-Wahrscheinlichkeit außerhalb [0, 1].")
            timestamp = datetime.fromtimestamp(int(item["t"]), tz=timezone.utc).isoformat()
            rows.append({
                "market_id": market_id or token_id,
                "source": "polymarket",
                "timestamp": timestamp,
                "probability": probability,
                "volume": item.get("volume"),
            })
        return rows

    @staticmethod
    def _epoch_seconds(value: int | str) -> int:
        if isinstance(value, int):
            return value
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Zeitangaben müssen Unix-Sekunden oder ISO-8601 sein.") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
