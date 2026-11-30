from datetime import date

import pytest

from pit_layer.cache.sqlite_store import SQLiteStore
from strategy_layer.prediction_market_service import PredictionMarketDataService


class FakePolymarketClient:
    def __init__(self, history=None):
        self.history = history if history is not None else [{
            "market_id": "condition-1",
            "source": "polymarket",
            "timestamp": "2024-01-02T00:00:00+00:00",
            "probability": 0.7,
            "volume": 12,
        }]
        self.market_calls = []
        self.history_calls = []

    def fetch_markets(self, **kwargs):
        self.market_calls.append(kwargs)
        return [{
            "market_id": "condition-1",
            "source": "polymarket",
            "question": "Will the Fed cut rates?",
            "ticker_mapping": None,
            "end_date": "2024-02-01",
            "metadata": {
                "clob_token_ids": ["no-token", "yes-token"],
                "outcomes": ["No", "Yes"],
            },
        }]

    def fetch_probability_history(self, token_id, **kwargs):
        self.history_calls.append((token_id, kwargs))
        return self.history


class FakeKalshiClient:
    def __init__(self):
        self.market_calls = []
        self.history_calls = []

    def fetch_markets(self, **kwargs):
        self.market_calls.append(kwargs)
        return [{
            "market_id": "FED-25",
            "source": "kalshi",
            "question": "Fed rate decision",
            "ticker_mapping": None,
            "end_date": "2025-01-01",
            "metadata": {},
        }]

    def fetch_probability_history(self, ticker, **kwargs):
        self.history_calls.append((ticker, kwargs))
        return [{
            "market_id": ticker,
            "source": "kalshi",
            "timestamp": "2024-01-02T00:00:00+00:00",
            "probability": 0.6,
            "volume": 20,
        }]


def test_load_polymarket_by_slug_and_cache_pit_history(tmp_path):
    store = SQLiteStore(str(tmp_path / "markets.db"))
    client = FakePolymarketClient()
    service = PredictionMarketDataService(store, polymarket_client=client)

    market = service.load_market_history(
        "polymarket", "fed-rate-cut", date(2024, 1, 1), date(2024, 1, 31)
    )

    assert market["market_id"] == "condition-1"
    assert market["ticker_mapping"] == {"ticker": "SPY"}
    assert client.market_calls[0]["slug"] == "fed-rate-cut"
    assert client.history_calls[0][0] == "yes-token"
    assert store.get_probability_pit(
        "condition-1", "2024-01-02T00:00:00Z", "polymarket"
    )["probability"] == pytest.approx(0.7)


def test_load_kalshi_by_ticker_uses_daily_history(tmp_path):
    store = SQLiteStore(str(tmp_path / "markets.db"))
    client = FakeKalshiClient()
    service = PredictionMarketDataService(store, kalshi_client=client)

    market = service.load_market_history(
        "kalshi", "FED-25", date(2024, 1, 1), date(2024, 1, 31)
    )

    assert market["market_id"] == "FED-25"
    assert client.market_calls[0] == {"status": None, "ticker": "FED-25", "limit": 10}
    assert client.history_calls[0][1]["period_interval"] == 1440
    assert store.get_probability_pit(
        "FED-25", "2024-01-03T00:00:00Z", "kalshi"
    )["probability"] == pytest.approx(0.6)


def test_direct_market_load_rejects_empty_history_and_invalid_dates(tmp_path):
    store = SQLiteStore(str(tmp_path / "markets.db"))
    service = PredictionMarketDataService(
        store, polymarket_client=FakePolymarketClient(history=[])
    )

    with pytest.raises(ValueError, match="keine historischen"):
        service.load_market_history(
            "polymarket", "fed-rate-cut", date(2024, 1, 1), date(2024, 1, 31)
        )
    with pytest.raises(ValueError, match="Startdatum"):
        service.load_market_history(
            "polymarket", "fed-rate-cut", date(2024, 2, 1), date(2024, 1, 31)
        )
    assert store.get_prediction_markets() == []
