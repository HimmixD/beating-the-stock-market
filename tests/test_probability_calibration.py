import pandas as pd
import pytest

from quant_engine.calibration import ProbabilityCalibrator
from quant_engine.kelly_sizer import FractionalKellySizer
from quant_engine.market_diagnostics import MarketDiagnostics
from strategy_layer.prediction_options_strategy import PredictionOptionsStrategy


def test_favorite_longshot_calibration_and_monotonicity():
    calibrator = ProbabilityCalibrator()
    calibrated = [calibrator.calibrate(probability) for probability in (0.05, 0.5, 0.9)]

    assert calibrated[0] < 0.05
    assert calibrated[1] == pytest.approx(0.5)
    assert calibrated[2] > 0.9
    assert calibrated == sorted(calibrated)
    assert calibrator.calibrate(0) == 0
    assert calibrator.calibrate(1) == 1


def test_calibrator_fits_only_resolutions_known_as_of_cutoff():
    calibrator = ProbabilityCalibrator()
    gamma = calibrator.fit_from_history(
        [
            {"probability": 0.2, "outcome": 0, "resolved_at": "2024-01-01T00:00:00Z"},
            {"probability": 0.8, "outcome": 1, "resolved_at": "2024-01-02T00:00:00Z"},
            {"probability": 0.2, "outcome": 1, "resolved_at": "2025-01-01T00:00:00Z"},
        ],
        as_of_timestamp="2024-12-31T00:00:00Z",
    )

    assert gamma > 1
    assert calibrator.gamma == gamma


def test_brier_log_loss_and_calibration_buckets():
    probs = [0.1, 0.9, 1.0]
    outcomes = [0, 1, 1]

    assert MarketDiagnostics.brier_score(probs, outcomes) == pytest.approx(0.02 / 3)
    assert MarketDiagnostics.log_loss(probs, outcomes) > 0
    buckets = MarketDiagnostics.calibration_buckets(probs, outcomes, n_bins=10)
    assert len(buckets) == 10
    assert buckets[1]["count"] == 1
    assert buckets[9]["observed_frequency"] == 1


def test_time_to_expiry_drift_uses_only_snapshots_through_close():
    history = pd.DataFrame({
        "timestamp": [
            "2024-01-01T00:00:00Z",
            "2024-01-01T12:00:00Z",
            "2024-01-03T00:00:00Z",
        ],
        "close_timestamp": ["2024-01-02T00:00:00Z"] * 3,
        "probability": [0.4, 0.6, 0.99],
    })

    result = MarketDiagnostics.time_to_expiry_drift(history, hours_before_close=24)

    assert result["start_probability"] == pytest.approx(0.4)
    assert result["end_probability"] == pytest.approx(0.6)
    assert result["drift"] == pytest.approx(0.2)
    assert result["observations"] == 2


def test_calibrated_or_smart_probability_can_drive_kelly_and_strategy():
    sizer = FractionalKellySizer(fraction=1, max_fraction=1)
    calibrated_size = sizer.size_fraction(0.5, 1, p_calibrated=0.9)
    whale_size = sizer.size_fraction(0.5, 1, smart_money_prob=0.8)
    strategy_signal = PredictionOptionsStrategy().generate_signal(
        0.5, 0.6, 0.3, p_calibrated=0.9
    )
    bearish_signal = PredictionOptionsStrategy().generate_signal(
        0.5, 0.4, 0.3, p_calibrated=0.1
    )

    assert calibrated_size == pytest.approx(0.8)
    assert whale_size == pytest.approx(0.6)
    assert strategy_signal.direction == "long"
    assert bearish_signal.direction == "short"


def test_kelly_guards_zero_probability_and_nonpositive_odds():
    sizer = FractionalKellySizer(fraction=1, max_fraction=1)

    assert sizer.size_fraction(0, 1) == 0
    assert sizer.size_fraction(0.9, 0) == 0
    assert sizer.size_fraction(0.9, -1) == 0
