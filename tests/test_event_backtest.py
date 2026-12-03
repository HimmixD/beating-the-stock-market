import pandas as pd
import pytest

from pit_layer.cache.sqlite_store import SQLiteStore
from strategy_layer.backtest_engine import EventDrivenBacktestEngine


def test_event_engine_uses_only_available_probabilities_and_lags_positions(tmp_path):
    store = SQLiteStore(str(tmp_path / "event.db"))
    dates = pd.date_range("2024-01-01", periods=5, freq="D")
    store.save_prediction_history([
        {
            "market_id": "market-1", "source": "polymarket",
            "timestamp": dates[1].isoformat(), "probability": 0.8,
        },
        {
            "market_id": "market-1", "source": "polymarket",
            "timestamp": dates[3].isoformat(), "probability": 0.1,
        },
    ])
    prices = pd.DataFrame({"Close": [100, 102, 104, 103, 101]}, index=dates)

    result = EventDrivenBacktestEngine(
        initial_capital=10_000, divergence_threshold=0.05, leverage=2
    ).run("market-1", "SPY", prices, store, source="polymarket", resolved_outcome=1)

    assert result.aligned_data.index[0] == dates[1]
    assert result.aligned_data["probability"].notna().all()
    assert result.aligned_data.loc[dates[2], "probability"] == pytest.approx(0.8)
    assert result.aligned_data.loc[dates[3], "probability"] == pytest.approx(0.1)
    assert result.aligned_data.loc[dates[1], "position"] == 0
    assert result.aligned_data.loc[dates[2], "position"] == pytest.approx(0.05)
    assert result.metrics.brier_score is not None
    assert result.metrics.max_drawdown <= 0


def test_event_engine_rejects_bad_prices_and_missing_history(tmp_path):
    store = SQLiteStore(str(tmp_path / "event.db"))
    engine = EventDrivenBacktestEngine()
    dates = pd.date_range("2024-01-01", periods=2, freq="D")
    with pytest.raises(ValueError, match="Keine Prediction"):
        engine.run(
            "missing", "SPY", pd.DataFrame({"Close": [10, 11]}, index=dates), store
        )
    store.save_prediction_history([{
        "market_id": "m", "source": "x", "timestamp": dates[0].isoformat(),
        "probability": 0.5,
    }])
    with pytest.raises(ValueError, match="positiv"):
        engine.run("m", "SPY", pd.DataFrame({"Close": [10, 0]}, index=dates), store)


def test_ticker_backtest_passes_signal_tuning_options_into_pit_discovery():
    class TunableDiscovery:
        def __init__(self):
            self.options_seen = []

        def get_ticker_signal(self, ticker, as_of_date=None, **options):
            self.options_seen.append(options)
            score = 0.8 if options["direct_weight"] == 2.0 else 0.1
            return {"aggregate_score": score, "matched_markets": [{"id": "m"}]}

    dates = pd.date_range("2024-01-01", periods=3, freq="D")
    prices = pd.DataFrame({"Close": [100.0, 110.0, 121.0]}, index=dates)
    discovery = TunableDiscovery()

    result = EventDrivenBacktestEngine().run_ticker(
        "AAPL",
        prices,
        discovery,
        signal_options={"direct_weight": 2.0},
    )

    assert all(option["direct_weight"] == 2.0 for option in discovery.options_seen)
    assert result.aligned_data["target_position"].iloc[0] > 0


def test_event_engine_models_iv_crush_for_warrants_not_knockouts(tmp_path):
    store = SQLiteStore(str(tmp_path / "event.db"))
    dates = pd.date_range("2024-01-01", periods=4, freq="D")
    store.save_prediction_history([{
        "market_id": "m", "source": "x", "timestamp": dates[0].isoformat(),
        "probability": 0.9,
    }])
    prices = pd.DataFrame({"Close": [100, 100, 100, 100]}, index=dates)
    common = {
        "initial_capital": 10_000, "divergence_threshold": 0.05,
        "spread_fraction": 0.0,
    }

    warrant = EventDrivenBacktestEngine(
        **common, product_type="warrant", iv_crush_fraction=0.2
    ).run("m", "SPY", prices, store, source="x")
    knock_out = EventDrivenBacktestEngine(
        **common, product_type="knock_out", iv_crush_fraction=0.2
    ).run("m", "SPY", prices, store, source="x")

    assert warrant.returns.sum() < knock_out.returns.sum()
    assert warrant.aligned_data["iv_crush_cost"].sum() > 0
    assert knock_out.aligned_data["iv_crush_cost"].sum() == 0
