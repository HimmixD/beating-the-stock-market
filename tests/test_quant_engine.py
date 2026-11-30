import pytest

from quant_engine.black_scholes import (
    black_scholes_greeks,
    black_scholes_price,
    implied_volatility,
    simulate_iv_crush,
)
from quant_engine.derivatives import TradeRepublicDerivative
from quant_engine.kelly_sizer import FractionalKellySizer


def test_black_scholes_reference_values_and_parity():
    call = black_scholes_price(100, 100, 1, 0.05, 0.2, "call")
    put = black_scholes_price(100, 100, 1, 0.05, 0.2, "put")
    assert call == pytest.approx(10.4506, abs=1e-4)
    assert put == pytest.approx(5.5735, abs=1e-4)
    assert call - put == pytest.approx(100 - 100 * 2.718281828 ** -0.05)


def test_greeks_and_dividend_yield():
    greeks = black_scholes_greeks(100, 100, 1, 0.05, 0.2, "call")
    assert greeks.delta == pytest.approx(0.6368, abs=1e-4)
    assert greeks.gamma == pytest.approx(0.01876, abs=1e-4)
    assert greeks.vega == pytest.approx(37.524, abs=0.01)
    assert greeks.theta < 0
    assert greeks.rho > 0
    assert black_scholes_price(100, 100, 1, 0.05, 0.2, "call", 0.02) < greeks.price


def test_implied_volatility_round_trip_and_arbitrage_bounds():
    price = black_scholes_price(105, 100, 0.75, 0.03, 0.42, "put", 0.01)
    assert implied_volatility(price, 105, 100, 0.75, 0.03, "put", 0.01) == pytest.approx(
        0.42, abs=1e-6
    )
    with pytest.raises(ValueError, match="Arbitragegrenzen"):
        implied_volatility(200, 100, 100, 1, 0.03, "call")


def test_iv_crush_and_expiry_boundaries():
    result = simulate_iv_crush(100, 100, 0.25, 0.02, 0.8, 0.5)
    assert result.post_event_price < result.original_price
    assert result.loss_fraction > 0
    assert black_scholes_price(105, 100, 0, 0.02, 0.2) == 5
    with pytest.raises(ValueError):
        simulate_iv_crush(100, 100, 1, 0.02, 0.2, 1.1)


def test_kelly_fraction_cap_and_bad_inputs():
    sizer = FractionalKellySizer(fraction=0.25, max_fraction=0.05)
    assert sizer.size_fraction(0.6, 2.0) == pytest.approx(0.05)
    assert sizer.size_fraction(0.3, 2.0) == 0
    assert sizer.position_eur(0.6, 2.0, 10_000) == pytest.approx(500)
    with pytest.raises(ValueError):
        sizer.size_fraction(1.1, 2.0)
    with pytest.raises(ValueError):
        sizer.size_fraction(float("nan"), 2.0)


def test_derivative_estimate_and_knockout_barriers():
    warrant = TradeRepublicDerivative("warrant", "long", 100, 95, volatility=0.3)
    assert warrant.estimate().estimated_market_price > warrant.estimate().fair_value
    ko = TradeRepublicDerivative("knock_out", "long", 100, 80)
    assert ko.estimate().fair_value > 0
    with pytest.raises(ValueError, match="unter"):
        TradeRepublicDerivative("knock_out", "long", 100, 101)
    with pytest.raises(ValueError, match="endlich"):
        TradeRepublicDerivative("warrant", "long", float("nan"), 100)


def test_black_scholes_rejects_non_finite_inputs():
    with pytest.raises(ValueError, match="endlich"):
        black_scholes_price(float("nan"), 100, 1, 0.03, 0.2)
