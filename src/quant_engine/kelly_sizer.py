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

    def size_fraction(self, probability: float, win_loss_ratio: float) -> float:
        if (
            not math.isfinite(probability) or not 0 <= probability <= 1
            or not math.isfinite(win_loss_ratio) or win_loss_ratio <= 0
        ):
            raise ValueError("Wahrscheinlichkeit oder Chance-Risiko-Verhältnis ungültig.")
        raw_kelly = probability - (1.0 - probability) / win_loss_ratio
        return min(self.max_fraction, max(0.0, raw_kelly * self.fraction))

    def position_eur(
        self, probability: float, win_loss_ratio: float, portfolio_value: float
    ) -> float:
        if not math.isfinite(portfolio_value) or portfolio_value <= 0:
            raise ValueError("Portfolio muss positiv sein.")
        return portfolio_value * self.size_fraction(probability, win_loss_ratio)
