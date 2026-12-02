import sqlite3

import pytest
import requests

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.polymarket_client import PolymarketClient
from strategy_layer.prediction_market_service import PredictionMarketDataService


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        return self.responses.pop(0)


def test_market_hygiene_rejects_disputes_and_low_volume():
    markets = [
        {"market_id": "valid", "volume": 12_000, "is_disputed": False},
        {"market_id": "challenged", "volume": 50_000, "disputeStatus": "challenged"},
        {"market_id": "illiquid", "volume": 9_999},
        {"market_id": "unknown-volume"},
    ]

    assert [
        market["market_id"]
        for market in PolymarketClient.filter_valid_markets(markets)
    ] == ["valid"]


def test_market_normalization_includes_market_hygiene_metadata():
    market = PolymarketClient._normalize_market({
        "conditionId": "condition",
        "clobTokenIds": '["yes-token"]',
        "volume": "12000",
        "liquidity": "3000",
        "createdAt": "2024-01-01T00:00:00Z",
        "endDate": "2024-02-01T00:00:00Z",
        "closed": False,
        "umaResolutionStatus": "proposed",
    })

    assert market["condition_id"] == "condition"
    assert market["clob_token_ids"] == ["yes-token"]
    assert market["volume"] == 12_000
    assert market["liquidity"] == 3_000
    assert market["is_disputed"] is False
    assert market["metadata"]["dispute_status"] == "proposed"


def test_whale_weighted_probability_uses_large_trade_volume_and_pit_cutoff():
    trades = [
        {
            "price": 0.2,
            "usd_size": 200,
            "timestamp": "2024-01-01T12:00:00Z",
        },
        {
            "price": 0.8,
            "usd_size": 4_000,
            "timestamp": "2024-01-02T12:00:00Z",
        },
        {
            "price": 0.99,
            "usd_size": 8_000,
            "timestamp": "2024-01-03T12:00:00Z",
        },
    ]

    latest = PredictionMarketDataService.calculate_whale_weighted_prob(
        trades, as_of_timestamp="2024-01-02T23:59:59Z"
    )
    earlier = PredictionMarketDataService.calculate_whale_weighted_prob(
        trades,
        whale_threshold_usd=1_000,
        as_of_timestamp="2024-01-01T23:59:59Z",
    )

    assert latest["raw_prob"] == pytest.approx((0.2 * 200 + 0.8 * 4_000) / 4_200)
    assert latest["smart_money_prob"] == pytest.approx(0.8)
    assert latest["whale_concentration_ratio"] == pytest.approx(4_000 / 4_200)
    assert earlier["raw_prob"] == pytest.approx(0.2)
    assert earlier["whale_concentration_ratio"] == 0


def test_order_book_and_trade_fetches_are_bounded_and_fail_deterministically():
    session = FakeSession([
        FakeResponse({"bids": [{"price": "0.6", "size": "20"}], "asks": []}),
        FakeResponse([
            {"price": "0.7", "size": "10", "timestamp": 1_700_000_000},
            {"price": "0.9", "size": "10", "timestamp": 1_800_000_000},
        ]),
    ])
    client = PolymarketClient(
        session=session, sleep=lambda _: None, jitter=lambda: 0.0
    )
    book = client.fetch_order_book("token")
    trades = client.fetch_trades(
        "condition",
        start_timestamp=1_699_999_999,
        end_timestamp=1_700_000_001,
        as_of_timestamp="2023-11-15T00:00:00Z",
    )

    assert book["bids"][0]["price"] == "0.6"
    assert session.calls[0][0].endswith("/book")
    assert len(trades) == 1
    assert trades[0]["timestamp"] == 1_700_000_000

    class BrokenSession:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("offline")

    offline = PolymarketClient(
        session=BrokenSession(), sleep=lambda _: None, jitter=lambda: 0.0
    )
    assert offline.fetch_markets() == []
    assert offline.fetch_order_book("token") is None


def test_existing_prediction_tables_migrate_without_losing_rows(tmp_path):
    database = str(tmp_path / "legacy-markets.db")
    with sqlite3.connect(database) as connection:
        connection.execute("""
            CREATE TABLE prediction_markets (
                market_id TEXT NOT NULL, source TEXT NOT NULL, question TEXT NOT NULL,
                ticker_mapping TEXT, slug TEXT, created_at TEXT, end_date TEXT,
                volume REAL, outcome_prices TEXT, clob_token_ids TEXT, metadata TEXT,
                PRIMARY KEY (market_id, source)
            )
        """)
        connection.execute(
            "INSERT INTO prediction_markets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("m1", "polymarket", "Question?", None, "slug", "2024-01-01",
             "2024-02-01", 100, "[]", "[]", "{}"),
        )
        connection.execute("""
            CREATE TABLE prediction_history (
                market_id TEXT NOT NULL, source TEXT NOT NULL, timestamp TEXT NOT NULL,
                probability REAL NOT NULL, volume REAL,
                PRIMARY KEY (market_id, source, timestamp)
            )
        """)
        connection.execute(
            "INSERT INTO prediction_history VALUES (?, ?, ?, ?, ?)",
            ("m1", "polymarket", "2024-01-01T00:00:00Z", 0.7, 100),
        )

    store = SQLiteStore(database)
    market = store.get_prediction_markets()[0]
    snapshot = store.get_probability_pit("m1", "2024-01-02T00:00:00Z")
    with sqlite3.connect(database) as connection:
        market_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(prediction_markets)")
        }
        history_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(prediction_history)")
        }

    assert (
        {"smart_money_prob", "liquidity", "created_at", "is_disputed"}
        <= market_columns
    )
    assert {"smart_money_prob", "liquidity", "is_disputed"} <= history_columns
    assert market["market_id"] == "m1"
    assert snapshot["probability"] == pytest.approx(0.7)


def test_prediction_history_round_trips_whale_snapshot_with_pit_filter(tmp_path):
    store = SQLiteStore(str(tmp_path / "history.db"))
    store.save_prediction_history([
        {
            "market_id": "m",
            "source": "polymarket",
            "timestamp": "2024-01-01T00:00:00Z",
            "probability": 0.6,
            "smart_money_prob": 0.8,
            "liquidity": 4_000,
            "is_disputed": False,
        }
    ])

    before = store.get_probability_pit("m", "2023-12-31T23:59:59Z")
    after = store.get_probability_pit("m", "2024-01-01T00:00:00Z")

    assert before is None
    assert after["smart_money_prob"] == pytest.approx(0.8)
    assert after["liquidity"] == pytest.approx(4_000)
    assert after["is_disputed"] is False
