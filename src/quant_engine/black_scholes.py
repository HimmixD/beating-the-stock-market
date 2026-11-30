"""Black-Scholes-Merton pricing, Greeks, implied volatility, and IV-crush risk."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

OptionType = Literal["call", "put"]


def _validate_inputs(
    spot: float,
    strike: float,
    time_to_expiry: float,
    volatility: float,
    rate: float = 0.0,
    dividend_yield: float = 0.0,
) -> None:
    if not all(map(math.isfinite, (
        spot, strike, time_to_expiry, volatility, rate, dividend_yield
    ))):
        raise ValueError("Black-Scholes-Parameter müssen endlich sein.")
    if spot <= 0 or strike <= 0:
        raise ValueError("Spot und Strike müssen positiv sein.")
    if time_to_expiry < 0 or volatility <= 0:
        raise ValueError("Laufzeit darf nicht negativ und Volatilität muss positiv sein.")


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _normal_pdf(value: float) -> float:
    return math.exp(-0.5 * value * value) / math.sqrt(2.0 * math.pi)


def _d1_d2(
    spot: float, strike: float, time_to_expiry: float,
    rate: float, volatility: float, dividend_yield: float,
) -> tuple[float, float]:
    root_time = math.sqrt(time_to_expiry)
    d1 = (
        math.log(spot / strike)
        + (rate - dividend_yield + 0.5 * volatility**2) * time_to_expiry
    ) / (volatility * root_time)
    return d1, d1 - volatility * root_time


def black_scholes_price(
    spot: float,
    strike: float,
    time_to_expiry: float,
    rate: float,
    volatility: float,
    option_type: OptionType = "call",
    dividend_yield: float = 0.0,
) -> float:
    _validate_inputs(spot, strike, time_to_expiry, volatility, rate, dividend_yield)
    _validate_option_type(option_type)
    if time_to_expiry == 0:
        return max(spot - strike, 0.0) if option_type == "call" else max(strike - spot, 0.0)
    d1, d2 = _d1_d2(spot, strike, time_to_expiry, rate, volatility, dividend_yield)
    discounted_spot = spot * math.exp(-dividend_yield * time_to_expiry)
    discounted_strike = strike * math.exp(-rate * time_to_expiry)
    if option_type == "call":
        return discounted_spot * _normal_cdf(d1) - discounted_strike * _normal_cdf(d2)
    return discounted_strike * _normal_cdf(-d2) - discounted_spot * _normal_cdf(-d1)


@dataclass(frozen=True)
class OptionGreeks:
    price: float
    delta: float
    gamma: float
    vega: float
    theta: float
    rho: float


def black_scholes_greeks(
    spot: float,
    strike: float,
    time_to_expiry: float,
    rate: float,
    volatility: float,
    option_type: OptionType = "call",
    dividend_yield: float = 0.0,
) -> OptionGreeks:
    _validate_inputs(spot, strike, time_to_expiry, volatility, rate, dividend_yield)
    _validate_option_type(option_type)
    price = black_scholes_price(
        spot, strike, time_to_expiry, rate, volatility, option_type, dividend_yield
    )
    if time_to_expiry == 0:
        delta = (1.0 if spot > strike else 0.0) if option_type == "call" else (
            -1.0 if spot < strike else 0.0
        )
        return OptionGreeks(price, delta, 0.0, 0.0, 0.0, 0.0)
    d1, d2 = _d1_d2(spot, strike, time_to_expiry, rate, volatility, dividend_yield)
    root_time = math.sqrt(time_to_expiry)
    discount_q = math.exp(-dividend_yield * time_to_expiry)
    discount_r = math.exp(-rate * time_to_expiry)
    gamma = discount_q * _normal_pdf(d1) / (spot * volatility * root_time)
    vega = spot * discount_q * _normal_pdf(d1) * root_time
    if option_type == "call":
        delta = discount_q * _normal_cdf(d1)
        theta = (
            -spot * discount_q * _normal_pdf(d1) * volatility / (2 * root_time)
            - rate * strike * discount_r * _normal_cdf(d2)
            + dividend_yield * spot * discount_q * _normal_cdf(d1)
        )
        rho = strike * time_to_expiry * discount_r * _normal_cdf(d2)
    else:
        delta = discount_q * (_normal_cdf(d1) - 1.0)
        theta = (
            -spot * discount_q * _normal_pdf(d1) * volatility / (2 * root_time)
            + rate * strike * discount_r * _normal_cdf(-d2)
            - dividend_yield * spot * discount_q * _normal_cdf(-d1)
        )
        rho = -strike * time_to_expiry * discount_r * _normal_cdf(-d2)
    return OptionGreeks(price, delta, gamma, vega, theta, rho)


def implied_volatility(
    market_price: float,
    spot: float,
    strike: float,
    time_to_expiry: float,
    rate: float,
    option_type: OptionType = "call",
    dividend_yield: float = 0.0,
    *,
    tolerance: float = 1e-8,
    max_iterations: int = 200,
) -> float:
    if (
        not math.isfinite(market_price) or market_price < 0
        or not math.isfinite(tolerance) or tolerance <= 0 or max_iterations < 1
    ):
        raise ValueError("Marktpreis und Solver-Parameter müssen gültig sein.")
    _validate_inputs(spot, strike, time_to_expiry, 0.2, rate, dividend_yield)
    _validate_option_type(option_type)
    if time_to_expiry == 0:
        raise ValueError("Implizite Volatilität ist bei Verfall nicht definiert.")
    discounted_spot = spot * math.exp(-dividend_yield * time_to_expiry)
    discounted_strike = strike * math.exp(-rate * time_to_expiry)
    lower_bound = max(
        discounted_spot - discounted_strike if option_type == "call"
        else discounted_strike - discounted_spot,
        0.0,
    )
    upper_bound = discounted_spot if option_type == "call" else discounted_strike
    if not lower_bound <= market_price < upper_bound:
        raise ValueError("Marktpreis liegt außerhalb der Black-Scholes-Arbitragegrenzen.")
    low, high = 1e-8, 8.0
    for _ in range(max_iterations):
        middle = (low + high) / 2
        price = black_scholes_price(
            spot, strike, time_to_expiry, rate, middle, option_type, dividend_yield
        )
        if abs(price - market_price) <= tolerance:
            return middle
        if price < market_price:
            low = middle
        else:
            high = middle
    return (low + high) / 2


@dataclass(frozen=True)
class IVCrushResult:
    original_price: float
    post_event_price: float
    loss_fraction: float
    volatility_after: float


def simulate_iv_crush(
    spot: float,
    strike: float,
    time_to_expiry: float,
    rate: float,
    volatility: float,
    crush_fraction: float,
    option_type: OptionType = "call",
    dividend_yield: float = 0.0,
) -> IVCrushResult:
    if not 0 <= crush_fraction <= 1:
        raise ValueError("IV-Crush muss in [0, 1] liegen.")
    after_volatility = volatility * (1.0 - crush_fraction)
    original = black_scholes_price(
        spot, strike, time_to_expiry, rate, volatility, option_type, dividend_yield
    )
    after = black_scholes_price(
        spot, strike, time_to_expiry, rate, max(after_volatility, 1e-8),
        option_type, dividend_yield,
    )
    return IVCrushResult(
        original, after, (original - after) / original if original else 0.0, after_volatility
    )


def _validate_option_type(option_type: str) -> None:
    if option_type not in ("call", "put"):
        raise ValueError("option_type muss 'call' oder 'put' sein.")
