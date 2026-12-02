"""Unauthenticated Polymarket Gamma and CLOB API client."""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from typing import Any

import requests

from pit_layer.clients.public_market_client import PublicMarketClient

logger = logging.getLogger(__name__)


class PolymarketClient:
    def __init__(self, *, session=None, **transport_options: Any) -> None:
        timeout = min(float(transport_options.pop("timeout", 8.0)), 8.0)
        transport_options["timeout"] = timeout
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

    def _safe_json(
        self, client: PublicMarketClient, path: str, params: dict[str, Any]
    ) -> Any:
        try:
            return client._get_json(path, params=params)
        except (ConnectionError, OSError, requests.RequestException) as exc:
            logger.warning("Polymarket request failed for %s: %s", path, exc)
            return None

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
        payload = self._safe_json(self.gamma, "/markets", params)
        if not isinstance(payload, list):
            logger.warning("Unexpected Polymarket markets response")
            return []
        markets = []
        for item in payload:
            try:
                markets.append(self._normalize_market(item))
            except (AttributeError, TypeError, ValueError, KeyError) as exc:
                logger.warning("Skipping malformed Polymarket market: %s", exc)
        return markets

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
        markets: dict[tuple[str, str], dict] = {}
        closed_states = (False, True) if include_closed else (False,)
        for closed in closed_states:
            offset = 0
            while pages_remaining:
                page = self.fetch_markets(
                    active=not closed, closed=closed,
                    limit=page_size, offset=offset,
                )
                pages_remaining -= 1
                for market in page:
                    markets[(market["source"], market["market_id"])] = market
                if len(page) < page_size or not pages_remaining:
                    break
                offset += page_size
            if not pages_remaining:
                break
        return list(markets.values())

    def fetch_events(self, *, active: bool | None = None, limit: int = 100) -> list:
        if limit <= 0:
            raise ValueError("limit muss positiv sein.")
        limit = min(limit, 100)
        params: dict[str, Any] = {"limit": limit}
        if active is not None:
            params["active"] = str(active).lower()
        payload = self._safe_json(self.gamma, "/events", params)
        if not isinstance(payload, list):
            logger.warning("Unexpected Polymarket events response")
            return []
        return payload

    def fetch_order_book(self, token_id: str) -> dict | None:
        if not token_id:
            raise ValueError("token_id darf nicht leer sein.")
        payload = self._safe_json(
            self.clob, "/book", {"token_id": token_id}
        )
        if not isinstance(payload, dict) or not payload:
            return None
        payload = dict(payload)
        payload.setdefault("as_of_timestamp", datetime.now(timezone.utc).isoformat())
        return payload

    def fetch_trades(
        self,
        market_id: str,
        *,
        start_timestamp: int | str | None = None,
        end_timestamp: int | str | None = None,
        as_of_timestamp: str | None = None,
    ) -> list[dict]:
        if not market_id:
            raise ValueError("market_id darf nicht leer sein.")
        params: dict[str, Any] = {"market": market_id}
        if start_timestamp is not None:
            params["after"] = self._epoch_seconds(start_timestamp)
        if end_timestamp is not None:
            params["before"] = self._epoch_seconds(end_timestamp)
        payload = self._safe_json(self.clob, "/trades", params)
        trades = (
            payload if isinstance(payload, list)
            else (payload.get("data") or payload.get("trades"))
            if isinstance(payload, dict) else None
        )
        if not isinstance(trades, list):
            return []
        start = (
            self._epoch_seconds(start_timestamp)
            if start_timestamp is not None else None
        )
        end = self._epoch_seconds(end_timestamp) if end_timestamp is not None else None
        cutoff = (
            self._epoch_seconds(as_of_timestamp)
            if as_of_timestamp is not None else end
        )
        return [
            trade for trade in trades
            if isinstance(trade, dict)
            and self._trade_epoch(trade) is not None
            and (start is None or self._trade_epoch(trade) >= start)
            and (end is None or self._trade_epoch(trade) <= end)
            and self._trade_epoch(trade) <= cutoff
        ] if cutoff is not None else [
            trade for trade in trades
            if isinstance(trade, dict)
            and (
                start is None or (
                    self._trade_epoch(trade) is not None
                    and self._trade_epoch(trade) >= start
                )
            )
        ]

    @classmethod
    def _normalize_market(cls, market: dict) -> dict:
        identifier = (
            market.get("conditionId")
            or market.get("condition_id")
            or market.get("id")
        )
        if not identifier:
            raise ValueError("Polymarket-Markt hat keine ID.")
        outcome_prices = cls._list_value(
            market.get("outcomePrices", market.get("outcome_prices"))
        )
        token_ids = cls._list_value(
            market.get("clobTokenIds", market.get("clob_token_ids"))
        )
        volume = cls._optional_float(market.get("volume"))
        liquidity = cls._optional_float(market.get("liquidity"))
        dispute_status = (
            market.get("disputeStatus")
            or market.get("resolutionStatus")
            or market.get("umaResolutionStatus")
        )
        is_disputed = cls._has_active_dispute(market)
        condition_id = str(
            market.get("conditionId") or market.get("condition_id") or identifier
        )
        closed_value = market.get("closed", False)
        closed = (
            closed_value.strip().casefold() in {"true", "1", "yes"}
            if isinstance(closed_value, str) else bool(closed_value)
        )
        return {
            "market_id": str(identifier),
            "source": "polymarket",
            "condition_id": condition_id,
            "question": str(market.get("question") or market.get("title") or ""),
            "slug": market.get("slug"),
            "created_at": (
                market.get("createdAt") or market.get("created_at")
                or market.get("startDate") or market.get("start_date")
            ),
            "ticker_mapping": market.get("ticker_mapping"),
            "end_date": (
                market.get("endDateIso")
                or market.get("endDate")
                or market.get("end_date")
            ),
            "volume": volume,
            "liquidity": liquidity,
            "closed": closed,
            "is_disputed": is_disputed,
            "dispute_status": dispute_status,
            "outcome_prices": outcome_prices,
            "clob_token_ids": token_ids,
            "metadata": {
                "volume": volume,
                "liquidity": liquidity,
                "outcome_prices": outcome_prices,
                "clob_token_ids": token_ids,
                "clobTokenIds": token_ids,
                "outcomes": cls._list_value(market.get("outcomes")),
                "raw_id": market.get("id"),
                "condition_id": condition_id,
                "closed": closed,
                "dispute_status": dispute_status,
                "is_disputed": is_disputed,
            },
        }

    @classmethod
    def filter_valid_markets(
        cls, markets: list[dict], min_volume_usd: float = 10_000.0
    ) -> list[dict]:
        if not math.isfinite(min_volume_usd) or min_volume_usd < 0:
            raise ValueError("min_volume_usd darf nicht negativ sein.")
        valid = []
        for market in markets:
            if cls._has_active_dispute(market):
                continue
            volume = cls._optional_float(market.get("volume"))
            if volume is None or volume < min_volume_usd:
                continue
            valid.append(market)
        return valid

    @staticmethod
    def _optional_float(value: Any) -> float | None:
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) and number >= 0 else None

    @staticmethod
    def _has_active_dispute(market: dict) -> bool:
        metadata = market.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        for key in (
            "is_disputed", "isDisputed", "disputed", "challenged", "disputeActive"
        ):
            value = market.get(key, metadata.get(key))
            if value is True or str(value).strip().casefold() in {"true", "1", "yes"}:
                return True
        statuses = (
            market.get("dispute_status"),
            market.get("disputeStatus"),
            market.get("resolutionStatus"),
            market.get("umaResolutionStatus"),
            metadata.get("dispute_status"),
            metadata.get("resolutionStatus"),
            metadata.get("umaResolutionStatus"),
        )
        active_statuses = {
            "disputed", "challenged", "active_dispute", "active challenge",
        }
        return any(
            isinstance(status, str) and status.strip().casefold() in active_statuses
            for status in statuses
        )

    @staticmethod
    def _trade_epoch(trade: dict) -> int | None:
        value = (
            trade.get("timestamp") or trade.get("createdAt")
            or trade.get("match_time") or trade.get("time")
        )
        if value is None:
            return None
        try:
            if isinstance(value, (int, float)):
                return int(value)
            return PolymarketClient._epoch_seconds(value)
        except (TypeError, ValueError, OverflowError):
            return None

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
        payload = self._safe_json(self.clob, "/prices-history", params)
        history = payload.get("history") if isinstance(payload, dict) else None
        if not isinstance(history, list):
            logger.warning("Unexpected Polymarket probability-history response")
            return []
        start = (
            self._epoch_seconds(start_timestamp)
            if start_timestamp is not None else None
        )
        end = (
            self._epoch_seconds(end_timestamp)
            if end_timestamp is not None else None
        )
        rows = []
        for item in history:
            epoch = int(item["t"])
            if (
                (start is not None and epoch < start)
                or (end is not None and epoch > end)
            ):
                continue
            probability = float(item["p"])
            if not 0 <= probability <= 1:
                raise ValueError("Polymarket-Wahrscheinlichkeit außerhalb [0, 1].")
            timestamp = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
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
        if isinstance(value, str) and value.isdigit():
            return int(value)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                "Zeitangaben müssen Unix-Sekunden oder ISO-8601 sein."
            ) from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
