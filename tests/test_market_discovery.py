import sqlite3

import pandas as pd
import pytest

from pit_layer.cache.sqlite_store import SQLiteStore
from strategy_layer.backtest_engine import EventDrivenBacktestEngine
from strategy_layer.entity_resolver import TickerEntityResolver
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.polarity_classifier import MarketPolarityClassifier
from strategy_layer.prediction_options_strategy import PredictionOptionsStrategy


def _market(market_id, question, created_at, source="polymarket", volume=1000):
    return {
        "market_id": market_id,
        "source": source,
        "question": question,
        "slug": market_id,
        "created_at": created_at,
        "end_date": "2026-01-01",
        "volume": volume,
        "outcome_prices": [0.85, 0.15],
        "clob_token_ids": ["yes-token", "no-token"],
        "metadata": {"outcomes": ["Yes", "No"]},
    }


def _seed_linked_market(store, market, relation, polarity, base_weight):
    store.save_prediction_markets([market])
    store.save_prediction_history([{
        "market_id": market["market_id"],
        "source": market["source"],
        "timestamp": market["created_at"],
        "probability": 0.85,
        "volume": market["volume"],
    }])
    store.save_ticker_market_link(
        "AMZN", market["market_id"], relation, polarity, 0.9, base_weight,
        source=market["source"],
    )


def test_polarity_parser_handles_threshold_questions_and_competitor_inversion():
    classifier = MarketPolarityClassifier(session=object())

    below = classifier.classify("Will Amazon close below $250?")
    above = classifier.classify("Will Amazon close above $250?")
    competitor = classifier.classify(
        "Microsoft Azure beats Q4 revenue", relation="competitor"
    )
    avoids_strike = classifier.classify(
        "UPS avoids nationwide strike", relation="supply_chain"
    )

    assert below == {"polarity": -1.0, "confidence": 0.9}
    assert above == {"polarity": 1.0, "confidence": 0.9}
    assert competitor["polarity"] == -1.0
    assert avoids_strike["polarity"] == 1.0


def test_entity_resolver_known_and_metadata_fallback():
    calls = []
    resolver = TickerEntityResolver(
        metadata_fetcher=lambda ticker: (
            calls.append(ticker)
            or {"longName": "Example Holdings, Inc.", "sector": "Industrials"}
        )
    )

    amzn_entities = resolver.resolve("AMZN")
    unknown_entities = resolver.resolve("XYZ")
    assert resolver.match_market("AMZN", "Microsoft Azure beats Q4 revenue").relation == "competitor"
    assert resolver.match_market("AMZN", "UPS avoids nationwide strike").relation == "supply_chain"
    assert any(entity.term == "Example Holdings" for entity in unknown_entities)
    assert any(entity.term == "AWS" for entity in amzn_entities)
    assert calls == ["AMZN", "XYZ"]


def test_discovery_aggregates_directional_scores_and_relations(tmp_path):
    store = SQLiteStore(str(tmp_path / "discovery.db"))
    _seed_linked_market(
        store,
        _market("below", "Will Amazon close below $250?", "2025-01-10"),
        "direct",
        -1.0,
        1.0,
    )
    _seed_linked_market(
        store,
        _market("azure", "Microsoft Azure beats Q4 revenue", "2025-01-10"),
        "competitor",
        -1.0,
        0.4,
    )
    _seed_linked_market(
        store,
        _market("ups", "UPS avoids nationwide strike", "2025-01-10"),
        "supply_chain",
        1.0,
        0.5,
    )
    engine = TickerMarketDiscoveryEngine(store)

    result = engine.get_ticker_signal("AMZN", as_of_date="2025-02-01")

    rows = {row["market_id"]: row for row in result["matched_markets"]}
    assert result["aggregate_score"] < -0.3
    assert rows["azure"]["relation"] == "competitor"
    assert rows["azure"]["contribution"] < 0
    assert rows["ups"]["contribution"] > 0


def test_discovery_weights_direct_signals_and_filters_by_volume(tmp_path):
    store = SQLiteStore(str(tmp_path / "weights.db"))
    _seed_linked_market(
        store,
        _market("direct", "Apple earnings beat?", "2025-01-10", volume=10_000),
        "direct",
        1.0,
        1.0,
    )
    _seed_linked_market(
        store,
        _market("supply", "Taiwan supply disruption?", "2025-01-10", volume=500),
        "supply_chain",
        -1.0,
        0.5,
    )
    engine = TickerMarketDiscoveryEngine(store)

    weighted = engine.get_ticker_signal(
        "AMZN",
        as_of_date="2025-02-01",
        direct_weight=2.0,
        indirect_weight=0.0,
        confidence_factor=0.8,
    )
    baseline = engine.get_ticker_signal("AMZN", as_of_date="2025-02-01")
    filtered = engine.get_ticker_signal(
        "AMZN", as_of_date="2025-02-01", min_volume=1_000
    )

    assert weighted["aggregate_score"] > baseline["aggregate_score"]
    assert len(weighted["matched_markets"]) == 2
    assert weighted["matched_markets"][0]["weight"] == pytest.approx(
        baseline["matched_markets"][0]["weight"] * 2 * 0.8
    )
    assert [row["market_id"] for row in filtered["matched_markets"]] == ["direct"]


def test_discovery_matches_ticker_from_market_slug_and_warns_when_unmatched(
    tmp_path, caplog
):
    class FakeMarketClient:
        def __init__(self, markets):
            self.markets = markets

        def fetch_all_markets(self, include_closed=False):
            return self.markets

    store = SQLiteStore(str(tmp_path / "slug.db"))
    market = _market("apple-event", "Will the product launch succeed?", "2025-01-01")
    market["slug"] = "aapl-iphone-earnings"
    engine = TickerMarketDiscoveryEngine(
        store,
        polymarket_client=FakeMarketClient([market]),
        kalshi_client=FakeMarketClient([]),
        entity_resolver=TickerEntityResolver(known_only=True),
    )

    result = engine.sync_live_markets(("AAPL", "MSFT"))

    assert result["matches_by_ticker"]["AAPL"] == 1
    assert result["matches_by_ticker"]["MSFT"] == 0
    assert "tested keywords: MSFT" in caplog.text
    assert store.get_ticker_market_links("AAPL")[0]["relation"] == "direct"


def test_pit_discovery_excludes_markets_created_after_as_of(tmp_path):
    store = SQLiteStore(str(tmp_path / "pit.db"))
    _seed_linked_market(
        store,
        _market("market-a", "Will Amazon close below $250?", "2025-01-10"),
        "direct",
        -1.0,
        1.0,
    )
    _seed_linked_market(
        store,
        _market("market-b", "Will Amazon close below $200?", "2025-02-15"),
        "direct",
        -1.0,
        1.0,
    )
    result = TickerMarketDiscoveryEngine(store).get_ticker_signal(
        "AMZN", as_of_date="2025-02-01"
    )

    assert [row["market_id"] for row in result["matched_markets"]] == ["market-a"]


def test_link_schema_migrates_and_allows_provider_local_id_collisions(tmp_path):
    database = str(tmp_path / "legacy.db")
    with sqlite3.connect(database) as connection:
        connection.execute("""
            CREATE TABLE ticker_market_links (
                ticker TEXT NOT NULL,
                market_id TEXT NOT NULL,
                relation TEXT NOT NULL,
                polarity REAL NOT NULL,
                confidence REAL NOT NULL,
                base_weight REAL NOT NULL,
                PRIMARY KEY (ticker, market_id)
            )
        """)
        connection.execute(
            "INSERT INTO ticker_market_links VALUES (?, ?, ?, ?, ?, ?)",
            ("AMZN", "shared-id", "direct", 1.0, 0.9, 1.0),
        )

    store = SQLiteStore(database)
    store.save_ticker_market_link(
        "AMZN", "shared-id", "direct", 1.0, 0.9, 1.0, source="polymarket"
    )
    store.save_ticker_market_link(
        "AMZN", "shared-id", "direct", 1.0, 0.9, 1.0, source="kalshi"
    )

    assert {row["source"] for row in store.get_ticker_market_links("AMZN")} == {
        "", "polymarket", "kalshi"
    }


def test_refresh_ticker_history_caches_sources_separately_and_bounds_history(tmp_path):
    class FakeClient:
        def __init__(self, source):
            self.source = source

        def fetch_all_markets(self, include_closed):
            assert include_closed is True
            return [_market(
                "shared-id",
                "Amazon beats Q4 revenue",
                "2025-01-01",
                source=self.source,
            )]

        def fetch_probability_history(self, identifier, **kwargs):
            assert identifier in {"yes-token", "shared-id"}
            assert kwargs["start_timestamp"] == 1735689600
            return [{
                "market_id": "shared-id",
                "source": self.source,
                "timestamp": "2025-01-02T00:00:00+00:00",
                "probability": 0.8,
                "volume": 500,
            }]

    store = SQLiteStore(str(tmp_path / "refresh.db"))
    engine = TickerMarketDiscoveryEngine(
        store,
        polymarket_client=FakeClient("polymarket"),
        kalshi_client=FakeClient("kalshi"),
        entity_resolver=TickerEntityResolver(metadata_fetcher=lambda _: {}),
        polarity_classifier=MarketPolarityClassifier(session=object()),
    )
    count = engine.refresh_ticker_history(
        "AMZN", "2025-01-01", "2025-01-04"
    )
    result = engine.get_ticker_signal("AMZN", as_of_date="2025-01-03")

    assert count == 2
    assert {row["source"] for row in result["matched_markets"]} == {
        "polymarket", "kalshi"
    }


def test_ticker_backtest_and_trade_signal_keep_bearish_direction(tmp_path):
    store = SQLiteStore(str(tmp_path / "backtest.db"))
    dates = pd.date_range("2025-01-10", periods=4, freq="D")
    market = _market("short-market", "Will Amazon close below $250?", "2025-01-01")
    store.save_prediction_markets([market])
    store.save_ticker_market_link(
        "AMZN", "short-market", "direct", -1.0, 0.9, 1.0, source="polymarket"
    )
    store.save_prediction_history([
        {
            "market_id": "short-market",
            "source": "polymarket",
            "timestamp": "2025-01-01",
            "probability": 0.85,
            "volume": 1000,
        }
    ])
    discovery = TickerMarketDiscoveryEngine(store)
    prices = pd.DataFrame({"Close": [100.0, 98.0, 96.0, 95.0]}, index=dates)
    result = EventDrivenBacktestEngine(initial_capital=10_000).run_ticker(
        "AMZN", prices, discovery, threshold=0.35
    )
    trade_signal = PredictionOptionsStrategy().generate_from_ticker_score(
        -0.7, 0.3, spot=100, strike=105, time_to_expiry=0.5, rate=0.03
    )

    assert result.aligned_data["target_position"].iloc[0] < 0
    assert result.aligned_data["position"].iloc[1] < 0
    assert abs(result.aligned_data["position"].iloc[1]) <= 0.05
    assert trade_signal.direction == "short"
    assert trade_signal.option_type == "put"
    assert trade_signal.product_type == "warrant"


def test_ticker_backtest_rejects_empty_pit_signal_set(tmp_path):
    store = SQLiteStore(str(tmp_path / "empty-backtest.db"))
    prices = pd.DataFrame(
        {"Close": [100.0, 101.0]},
        index=pd.date_range("2025-01-10", periods=2, freq="D"),
    )

    with pytest.raises(ValueError, match="Keine Point-in-Time Prediction-Market-Signale"):
        EventDrivenBacktestEngine().run_ticker(
            "AMZN", prices, TickerMarketDiscoveryEngine(store)
        )
