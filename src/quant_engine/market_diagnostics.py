"""Offline diagnostics for probabilistic market forecasts."""

from __future__ import annotations

import math
from collections.abc import Iterable

import pandas as pd


class MarketDiagnostics:
    @staticmethod
    def _validated(
        probs: Iterable[float], outcomes: Iterable[int | bool]
    ) -> tuple[list[float], list[int]]:
        probabilities = [float(value) for value in probs]
        raw_results = list(outcomes)
        if any(value not in (0, 1, False, True) for value in raw_results):
            raise ValueError("Ergebnisse müssen binär (0 oder 1) sein.")
        results = [int(value) for value in raw_results]
        if not probabilities or len(probabilities) != len(results):
            raise ValueError(
                "Wahrscheinlichkeiten und Ergebnisse müssen gleich lang sein."
            )
        if any(
            not math.isfinite(value) or not 0 <= value <= 1
            for value in probabilities
        ):
            raise ValueError("Wahrscheinlichkeiten müssen in [0, 1] liegen.")
        return probabilities, results

    @classmethod
    def brier_score(
        cls, probs: Iterable[float], outcomes: Iterable[int | bool]
    ) -> float:
        probabilities, results = cls._validated(probs, outcomes)
        return sum(
            (probability - outcome) ** 2
            for probability, outcome in zip(probabilities, results)
        ) / len(results)

    @classmethod
    def log_loss(
        cls, probs: Iterable[float], outcomes: Iterable[int | bool]
    ) -> float:
        probabilities, results = cls._validated(probs, outcomes)
        epsilon = 1e-15
        return -sum(
            outcome * math.log(max(epsilon, probability))
            + (1 - outcome) * math.log(max(epsilon, 1 - probability))
            for probability, outcome in zip(probabilities, results)
        ) / len(results)

    @classmethod
    def calibration_buckets(
        cls,
        probs: Iterable[float],
        outcomes: Iterable[int | bool],
        n_bins: int = 10,
    ) -> list[dict[str, float | int]]:
        probabilities, results = cls._validated(probs, outcomes)
        if n_bins <= 0:
            raise ValueError("n_bins muss positiv sein.")
        bins: list[list[tuple[float, int]]] = [[] for _ in range(n_bins)]
        for probability, outcome in zip(probabilities, results):
            index = min(int(probability * n_bins), n_bins - 1)
            bins[index].append((probability, outcome))
        return [
            {
                "bucket": index,
                "lower_bound": index / n_bins,
                "upper_bound": (index + 1) / n_bins,
                "count": len(values),
                "mean_probability": (
                    sum(probability for probability, _ in values) / len(values)
                    if values else 0.0
                ),
                "observed_frequency": (
                    sum(outcome for _, outcome in values) / len(values)
                    if values else 0.0
                ),
            }
            for index, values in enumerate(bins)
        ]

    @staticmethod
    def time_to_expiry_drift(
        history_df: pd.DataFrame, hours_before_close: float = 24
    ) -> dict[str, float | int]:
        if not math.isfinite(hours_before_close) or hours_before_close <= 0:
            raise ValueError("hours_before_close muss positiv sein.")
        if not {"timestamp", "probability"}.issubset(history_df.columns):
            raise ValueError("Historie benötigt timestamp und probability.")
        if history_df.empty:
            raise ValueError("Historie darf nicht leer sein.")
        close_column = next(
            (
                name for name in (
                    "close_timestamp", "end_date", "resolution_timestamp"
                )
                if name in history_df.columns
            ),
            None,
        )
        timestamps = pd.to_datetime(history_df["timestamp"], utc=True, errors="raise")
        probabilities = pd.to_numeric(history_df["probability"], errors="raise")
        if (
            probabilities.isna().any()
            or ((probabilities < 0) | (probabilities > 1)).any()
        ):
            raise ValueError("Wahrscheinlichkeiten müssen in [0, 1] liegen.")
        close = (
            pd.to_datetime(history_df[close_column], utc=True, errors="raise").max()
            if close_column
            else timestamps.max()
        )
        window_start = close - pd.Timedelta(hours=hours_before_close)
        in_window = (timestamps >= window_start) & (timestamps <= close)
        selected = (
            pd.DataFrame({"timestamp": timestamps, "probability": probabilities})
            .loc[in_window]
            .sort_values("timestamp")["probability"]
        )
        if selected.empty:
            raise ValueError(
                "Keine Wahrscheinlichkeits-Snapshots im Ablaufzeitfenster."
            )
        start_probability = float(selected.iloc[0])
        end_probability = float(selected.iloc[-1])
        return {
            "hours_before_close": float(hours_before_close),
            "start_probability": start_probability,
            "end_probability": end_probability,
            "drift": end_probability - start_probability,
            "observations": int(len(selected)),
        }
