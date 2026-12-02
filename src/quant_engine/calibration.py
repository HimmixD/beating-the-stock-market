"""Calibration for prediction-market probabilities."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping


class ProbabilityCalibrator:
    def __init__(self, gamma: float = 1.15) -> None:
        self._validate_gamma(gamma)
        self.gamma = float(gamma)

    @staticmethod
    def _validate_gamma(gamma: float) -> None:
        if not math.isfinite(gamma) or gamma <= 1:
            raise ValueError("gamma muss endlich und größer als 1 sein.")

    def calibrate(self, probability: float) -> float:
        if not math.isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError("Wahrscheinlichkeit muss in [0, 1] liegen.")
        if probability in (0, 1):
            return float(probability)
        positive = probability**self.gamma
        negative = (1.0 - probability) ** self.gamma
        return positive / (positive + negative)

    def fit_from_history(
        self,
        resolved_markets: Iterable[Mapping[str, object]],
        *,
        as_of_timestamp: str | None = None,
    ) -> float:
        """Fit gamma by minimizing Brier score over outcomes known by the cutoff."""
        rows: list[tuple[float, int]] = []
        cutoff = None
        if as_of_timestamp is not None:
            from datetime import datetime, timezone

            cutoff = datetime.fromisoformat(
                as_of_timestamp.replace("Z", "+00:00")
            )
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
            cutoff = cutoff.astimezone(timezone.utc)

        for market in resolved_markets:
            if cutoff is not None:
                resolved_at = market.get(
                    "resolved_at", market.get("resolution_timestamp")
                )
                if not isinstance(resolved_at, str):
                    continue
                from datetime import datetime, timezone

                timestamp = datetime.fromisoformat(resolved_at.replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                if timestamp.astimezone(timezone.utc) > cutoff:
                    continue
            probability = float(market["probability"])
            outcome = market["outcome"]
            if (
                not math.isfinite(probability) or not 0 <= probability <= 1
                or outcome not in (0, 1, False, True)
            ):
                raise ValueError("Ungültige aufgelöste Marktbeobachtung.")
            rows.append((probability, int(outcome)))
        if not rows:
            raise ValueError("Keine bis zum Stichtag aufgelösten Märkte verfügbar.")

        best_gamma = self.gamma
        best_score = math.inf
        # A bounded grid avoids an optional numerical-optimization dependency.
        for step in range(1, 401):
            gamma = 1.0 + step * 0.01
            score = sum(
                (
                    self._calibrate_with_gamma(probability, gamma) - outcome
                ) ** 2
                for probability, outcome in rows
            ) / len(rows)
            if score < best_score:
                best_gamma, best_score = gamma, score
        self.gamma = best_gamma
        return self.gamma

    @staticmethod
    def _calibrate_with_gamma(probability: float, gamma: float) -> float:
        if probability in (0, 1):
            return probability
        positive = probability**gamma
        negative = (1.0 - probability) ** gamma
        return positive / (positive + negative)
