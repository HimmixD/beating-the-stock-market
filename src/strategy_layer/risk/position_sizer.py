import math
from dataclasses import dataclass

from quant_engine.kelly_sizer import FractionalKellySizer


@dataclass(frozen=True)
class PositionSizer:
    fractional_kelly: float = 0.5
    max_position: float = 1.0

    def __post_init__(self):
        if (
            not math.isfinite(self.fractional_kelly)
            or not 0 < self.fractional_kelly <= 1
            or not math.isfinite(self.max_position)
            or self.max_position <= 0
        ):
            raise ValueError("fractional_kelly muss in (0, 1] liegen.")

    def kelly(self, win_probability: float, win_loss_ratio: float) -> float:
        return FractionalKellySizer(
            fraction=self.fractional_kelly,
            max_fraction=min(1.0, self.max_position),
        ).size_fraction(win_probability, win_loss_ratio)
