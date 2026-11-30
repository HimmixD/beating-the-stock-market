import pytest

from execution.broker_interface import OrderInstruction, TradeRepublicManualBridge
from strategy_layer.event_mapper import EventMapper
from strategy_layer.prediction_options_strategy import PredictionOptionsStrategy


def test_event_mapper_and_divergence_product_selection():
    assert EventMapper().map_question("Will the Fed raise interest rates?").ticker == "SPY"
    assert EventMapper().map_question("Will NVIDIA beat earnings?").ticker == "NVDA"
    strategy = PredictionOptionsStrategy(divergence_threshold=0.05)
    high_iv = strategy.generate_signal(0.7, 0.55, 0.8)
    normal_iv = strategy.generate_signal(0.3, 0.5, 0.3, spot=100, strike=100, time_to_expiry=0.5)
    flat = strategy.generate_signal(0.52, 0.5, 0.3)
    assert high_iv.direction == "long" and high_iv.product_type == "knock_out"
    assert normal_iv.direction == "short" and normal_iv.product_type == "warrant"
    assert 0.4 <= normal_iv.target_delta <= 0.65
    assert flat.direction == "flat"
    with pytest.raises(ValueError):
        strategy.generate_signal(1.2, 0.5, 0.3)


def test_trade_republic_bridge_builds_manual_only_order():
    instruction = OrderInstruction(
        "spy", "long", "knock_out", 3.0, 90.0, 500.0, stop_loss=95.0,
    )
    payload = TradeRepublicManualBridge().create_order(instruction)
    assert payload["underlying"] == "SPY"
    assert payload["position_size_eur"] == 500.0
    assert payload["requires_user_confirmation"] is True
    with pytest.raises(ValueError):
        TradeRepublicManualBridge().create_order(
            OrderInstruction("", "long", "warrant", 2.0, 100.0, 100.0)
        )
