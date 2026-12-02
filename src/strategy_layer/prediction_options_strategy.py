"""Prediction-market divergence signal and retail-derivative selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from quant_engine.black_scholes import black_scholes_greeks


@dataclass(frozen=True)
class EventSignal:
    direction: Literal["long", "short", "flat"]
    divergence: float
    product_type: Literal["warrant", "knock_out"] | None
    option_type: Literal["call", "put"] | None
    target_delta: float | None
    suggested_leverage: float | None
    reason: str


class PredictionOptionsStrategy:
    def __init__(
        self, divergence_threshold: float = 0.05, high_iv_threshold: float = 0.6
    ) -> None:
        if not 0 <= divergence_threshold < 1:
            raise ValueError("Divergenzschwelle muss in [0, 1) liegen.")
        if high_iv_threshold <= 0:
            raise ValueError("IV-Schwelle muss positiv sein.")
        self.divergence_threshold = divergence_threshold
        self.high_iv_threshold = high_iv_threshold

    def generate_from_ticker_score(
        self,
        aggregate_score: float,
        implied_volatility: float,
        **pricing_inputs: float,
    ) -> EventSignal:
        if not -1 <= aggregate_score <= 1:
            raise ValueError("Aggregierter Ticker-Score muss in [-1, 1] liegen.")
        return self.generate_signal(
            0.5 + aggregate_score / 2,
            0.5,
            implied_volatility,
            **pricing_inputs,
        )

    def generate_signal(
        self,
        prediction_probability: float,
        market_implied_probability: float,
        implied_volatility: float,
        *,
        spot: float | None = None,
        strike: float | None = None,
        time_to_expiry: float | None = None,
        rate: float = 0.0,
        p_calibrated: float | None = None,
        smart_money_prob: float | None = None,
    ) -> EventSignal:
        for value in (prediction_probability, market_implied_probability):
            if not 0 <= value <= 1:
                raise ValueError("Wahrscheinlichkeiten müssen in [0, 1] liegen.")
        if p_calibrated is not None:
            prediction_probability = p_calibrated
        elif smart_money_prob is not None:
            prediction_probability = smart_money_prob
        if not 0 <= prediction_probability <= 1:
            raise ValueError("Wahrscheinlichkeiten müssen in [0, 1] liegen.")
        if implied_volatility < 0:
            raise ValueError("Implizite Volatilität darf nicht negativ sein.")
        divergence = prediction_probability - market_implied_probability
        if abs(divergence) < self.divergence_threshold:
            return EventSignal(
                "flat", divergence, None, None, None, None,
                "Keine ausreichend starke Abweichung.",
            )
        direction = "long" if divergence > 0 else "short"
        option_type = "call" if direction == "long" else "put"
        if implied_volatility >= self.high_iv_threshold:
            return EventSignal(
                direction, divergence, "knock_out", option_type, None, 3.0,
                "Hohe IV: Knock-Out zur Vermeidung des direkten IV-Crush-Risikos; "
                "Barriere mit ausreichendem Abstand wählen.",
            )
        delta = self._target_delta(
            direction, spot, strike, time_to_expiry, rate, implied_volatility
        )
        return EventSignal(
            direction, divergence, "warrant", option_type, delta, None,
            "Normale IV: Optionsschein mit Ziel-Delta 0,40 bis 0,65.",
        )

    @staticmethod
    def _target_delta(
        direction: str,
        spot: float | None,
        strike: float | None,
        time_to_expiry: float | None,
        rate: float,
        volatility: float,
    ) -> float:
        if (
            spot is None or strike is None or time_to_expiry is None
            or volatility <= 0
        ):
            return 0.5
        greeks = black_scholes_greeks(
            spot, strike, time_to_expiry, rate, volatility,
            "call" if direction == "long" else "put",
        )
        absolute_delta = abs(greeks.delta)
        return min(0.65, max(0.40, absolute_delta))
