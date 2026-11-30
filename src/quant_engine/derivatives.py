"""Transparent, approximate pricing for manually traded retail derivatives."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from quant_engine.black_scholes import black_scholes_greeks

ProductType = Literal["warrant", "knock_out"]
Direction = Literal["long", "short"]


@dataclass(frozen=True)
class DerivativeEstimate:
    fair_value: float
    estimated_market_price: float
    effective_leverage: float
    financing_cost: float


@dataclass(frozen=True)
class TradeRepublicDerivative:
    product_type: ProductType
    direction: Direction
    spot: float
    strike_or_barrier: float
    time_to_expiry: float = 1.0
    volatility: float = 0.3
    rate: float = 0.03
    dividend_yield: float = 0.0
    conversion_ratio: float = 1.0
    issuer_spread: float = 0.02
    financing_rate: float = 0.05

    def __post_init__(self) -> None:
        if self.product_type not in ("warrant", "knock_out"):
            raise ValueError("Unbekannter Derivattyp.")
        if self.direction not in ("long", "short"):
            raise ValueError("Richtung muss long oder short sein.")
        if not all(map(math.isfinite, (
            self.spot, self.strike_or_barrier, self.time_to_expiry,
            self.volatility, self.rate, self.dividend_yield,
            self.conversion_ratio, self.issuer_spread, self.financing_rate,
        ))):
            raise ValueError("Derivatparameter müssen endlich sein.")
        if self.spot <= 0 or self.strike_or_barrier <= 0 or self.conversion_ratio <= 0:
            raise ValueError("Kurse, Schwelle und Bezugsverhältnis müssen positiv sein.")
        if self.time_to_expiry < 0 or not 0 <= self.issuer_spread <= 0.1:
            raise ValueError("Laufzeit oder Emittenten-Spread ungültig.")
        if self.product_type == "knock_out":
            if self.direction == "long" and self.strike_or_barrier >= self.spot:
                raise ValueError("Long-Knock-Out-Barriere muss unter dem Spot liegen.")
            if self.direction == "short" and self.strike_or_barrier <= self.spot:
                raise ValueError("Short-Knock-Out-Barriere muss über dem Spot liegen.")

    def estimate(self) -> DerivativeEstimate:
        financing_cost = self.spot * self.financing_rate * self.time_to_expiry
        if self.product_type == "warrant":
            greeks = black_scholes_greeks(
                self.spot, self.strike_or_barrier, self.time_to_expiry,
                self.rate, self.volatility,
                "call" if self.direction == "long" else "put",
                self.dividend_yield,
            )
            fair = greeks.price * self.conversion_ratio
            leverage = (
                abs(greeks.delta) * self.spot / greeks.price
                if greeks.price > 0 else 0.0
            )
        else:
            intrinsic = (
                self.spot - self.strike_or_barrier
                if self.direction == "long"
                else self.strike_or_barrier - self.spot
            )
            fair = max(intrinsic - financing_cost, 0.0) * self.conversion_ratio
            leverage = self.spot / intrinsic if intrinsic > 0 else float("inf")
        return DerivativeEstimate(
            fair_value=fair,
            estimated_market_price=fair * (1.0 + self.issuer_spread),
            effective_leverage=leverage,
            financing_cost=financing_cost,
        )
