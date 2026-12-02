"""Capped fractional Kelly sizing for binary event trades."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class FractionalKellySizer:
    fraction: float = 0.25
    max_fraction: float = 0.05

    def __post_init__(self) -> None:
        if not math.isfinite(self.fraction) or not 0 < self.fraction <= 1:
            raise ValueError("Kelly fraction muss in (0, 1] liegen.")
        if not math.isfinite(self.max_fraction) or not 0 < self.max_fraction <= 1:
            raise ValueError("Positionsobergrenze muss in (0, 1] liegen.")

    def size_fraction(
        self,
        probability: float,
        win_loss_ratio: float,
        *,
        p_calibrated: float | None = None,
        smart_money_prob: float | None = None,
    ) -> float:
        if p_calibrated is not None:
            probability = p_calibrated
        elif smart_money_prob is not None:
            probability = smart_money_prob
        if (
            not math.isfinite(probability) or not 0 <= probability <= 1
            or not math.isfinite(win_loss_ratio)
        ):
            raise ValueError("Wahrscheinlichkeit oder Chance-Risiko-Verhältnis ungültig.")
        if probability == 0 or win_loss_ratio <= 0:
            return 0.0
        raw_kelly = probability - (1.0 - probability) / win_loss_ratio
        return min(self.max_fraction, max(0.0, raw_kelly * self.fraction))

    def position_eur(
        self,
        probability: float,
        win_loss_ratio: float,
        portfolio_value: float,
        *,
        p_calibrated: float | None = None,
        smart_money_prob: float | None = None,
    ) -> float:
        if not math.isfinite(portfolio_value) or portfolio_value <= 0:
            raise ValueError("Portfolio muss positiv sein.")
        return portfolio_value * self.size_fraction(
            probability,
            win_loss_ratio,
            p_calibrated=p_calibrated,
            smart_money_prob=smart_money_prob,
        )


KellySizer = FractionalKellySizer
