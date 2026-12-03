"""Point-in-time event-driven backtesting for cached prediction probabilities."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Protocol

import pandas as pd

from pit_layer.cache.sqlite_store import SQLiteStore
from quant_engine.kelly_sizer import FractionalKellySizer
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.statistics import HypothesisTester

__all__ = [
    "Strategy",
    "BacktestResult",
    "BacktestEngine",
    "EventBacktestMetrics",
    "EventBacktestResult",
    "EventDrivenBacktestEngine",
]


class Strategy(Protocol):
    def generate_signals(self, data: pd.DataFrame) -> pd.Series: ...


@dataclass(frozen=True)
class BacktestResult:
    returns: pd.Series
    equity: pd.Series
    positions: pd.Series

    @property
    def total_return(self) -> float:
        return (
            float(self.equity.iloc[-1] / self.equity.iloc[0] - 1.0)
            if not self.equity.empty else 0.0
        )


class BacktestEngine:
    def __init__(
        self, initial_capital: float = 1.0, transaction_cost_bps: float = 0.0
    ) -> None:
        if initial_capital <= 0 or transaction_cost_bps < 0:
            raise ValueError(
                "initial_capital muss positiv und Kosten dürfen nicht negativ sein."
            )
        self.initial_capital = float(initial_capital)
        self.transaction_cost = transaction_cost_bps / 10_000

    def run(
        self,
        data: pd.DataFrame,
        strategy: Strategy,
        regime_filter: object | None = None,
    ) -> BacktestResult:
        self._validate_data(data)
        required_columns = tuple(
            getattr(strategy, "required_columns", tuple(data.columns))
        )
        missing_columns = set(required_columns) - set(data.columns)
        if missing_columns:
            raise ValueError(
                "Strategie benötigt fehlende Spalten: "
                + ", ".join(sorted(missing_columns))
            )
        strategy_data = data.loc[:, list(required_columns)].copy()
        signals = strategy.generate_signals(strategy_data).reindex(data.index).fillna(0.0)
        if regime_filter is not None:
            enabled = regime_filter.is_enabled(data)
            signals = signals.where(enabled.reindex(data.index).fillna(False), 0.0)
        positions = signals.clip(-1.0, 1.0).shift(1).fillna(0.0)
        asset_returns = data["Close"].pct_change().fillna(0.0)
        turnover = positions.diff().abs().fillna(positions.abs())
        returns = positions * asset_returns - turnover * self.transaction_cost
        equity = self.initial_capital * (1.0 + returns).cumprod()
        return BacktestResult(returns=returns, equity=equity, positions=positions)

    @staticmethod
    def _validate_data(data: pd.DataFrame) -> None:
        if not isinstance(data.index, pd.DatetimeIndex):
            raise TypeError("Backtestdaten benötigen einen DatetimeIndex.")
        if data.index.has_duplicates or not data.index.is_monotonic_increasing:
            raise ValueError(
                "Backtestdaten müssen eindeutige, aufsteigende Daten enthalten."
            )
        if "Close" not in data.columns:
            raise ValueError("Backtestdaten benötigen eine Close-Spalte.")


@dataclass(frozen=True)
class EventBacktestMetrics:
    total_return: float
    cagr: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    win_rate: float
    profit_factor: float
    brier_score: float | None
    p_value: float | None


@dataclass(frozen=True)
class EventBacktestResult:
    aligned_data: pd.DataFrame
    returns: pd.Series
    equity: pd.Series
    trades: pd.DataFrame
    metrics: EventBacktestMetrics


class EventDrivenBacktestEngine:
    def __init__(
        self,
        *,
        initial_capital: float = 10_000.0,
        kelly_sizer: FractionalKellySizer | None = None,
        baseline_probability: float = 0.5,
        divergence_threshold: float = 0.05,
        win_loss_ratio: float = 1.0,
        leverage: float = 1.0,
        spread_fraction: float = 0.0,
        product_type: Literal["warrant", "knock_out"] = "warrant",
        iv_crush_fraction: float = 0.0,
        periods_per_year: int = 252,
    ) -> None:
        numeric_values = (
            initial_capital, baseline_probability, divergence_threshold,
            win_loss_ratio, leverage, spread_fraction, iv_crush_fraction,
        )
        if not all(map(math.isfinite, numeric_values)):
            raise ValueError("Backtest-Parameter müssen endlich sein.")
        if initial_capital <= 0 or win_loss_ratio <= 0 or leverage <= 0:
            raise ValueError("Kapital, Chance-Risiko-Verhältnis und Hebel müssen positiv sein.")
        if not 0 <= baseline_probability <= 1 or not 0 <= divergence_threshold < 1:
            raise ValueError("Wahrscheinlichkeit oder Divergenzschwelle ungültig.")
        if spread_fraction < 0 or periods_per_year <= 0:
            raise ValueError("Spread oder Periodisierung ungültig.")
        if product_type not in ("warrant", "knock_out"):
            raise ValueError("Unbekannter Produkttyp.")
        if not 0 <= iv_crush_fraction <= 1:
            raise ValueError("IV-Crush muss in [0, 1] liegen.")
        self.initial_capital = initial_capital
        self.kelly_sizer = kelly_sizer or FractionalKellySizer()
        self.baseline_probability = baseline_probability
        self.divergence_threshold = divergence_threshold
        self.win_loss_ratio = win_loss_ratio
        self.leverage = leverage
        self.spread_fraction = spread_fraction
        self.product_type = product_type
        self.iv_crush_fraction = iv_crush_fraction
        self.periods_per_year = periods_per_year

    def run_ticker(
        self,
        ticker: str,
        prices: pd.DataFrame,
        discovery_engine: TickerMarketDiscoveryEngine,
        *,
        threshold: float = 0.35,
        signal_options: dict | None = None,
    ) -> EventBacktestResult:
        """Backtest aggregate ticker signals using only market data known at each bar."""
        if not math.isfinite(threshold) or not 0 <= threshold < 1:
            raise ValueError("Signal-Schwelle muss in [0, 1) liegen.")
        if not isinstance(prices.index, pd.DatetimeIndex):
            raise TypeError("Preisdaten benötigen einen DatetimeIndex.")
        if prices.empty or "Close" not in prices:
            raise ValueError("Preisdaten benötigen mindestens eine Close-Spalte.")
        if prices.index.has_duplicates or not prices.index.is_monotonic_increasing:
            raise ValueError("Preisdaten müssen eindeutige, aufsteigende Zeitstempel haben.")
        if prices["Close"].isna().any() or (prices["Close"] <= 0).any():
            raise ValueError("Schlusskurse müssen vollständig und positiv sein.")

        rows = []
        for timestamp in prices.index:
            as_of = pd.Timestamp(timestamp).isoformat()
            signal = discovery_engine.get_ticker_signal(
                ticker, as_of_date=as_of, **(signal_options or {})
            )
            score = float(signal["aggregate_score"])
            if not -1 <= score <= 1:
                raise ValueError("Aggregierter Ticker-Score liegt außerhalb [-1, 1].")
            probability = 0.5 + abs(score) / 2
            allocation = self.kelly_sizer.size_fraction(
                probability, self.win_loss_ratio
            )
            target = (
                math.copysign(allocation, score) if abs(score) >= threshold else 0.0
            )
            rows.append({
                "aggregate_score": score,
                "probability": probability,
                "target_position": target,
                "market_count": len(signal["matched_markets"]),
                "matched_markets": signal["matched_markets"],
            })
        if not any(row["market_count"] for row in rows):
            raise ValueError(
                f"Keine Point-in-Time Prediction-Market-Signale für {ticker} "
                "im Backtest-Zeitraum gefunden."
            )
        aligned = prices.loc[:, ["Close"]].copy()
        aligned = aligned.join(pd.DataFrame(rows, index=prices.index))
        aligned["position"] = aligned["target_position"].shift(1).fillna(0.0)
        aligned["underlying_return"] = aligned["Close"].pct_change().fillna(0.0)
        turnover = aligned["position"].diff().abs().fillna(aligned["position"].abs())
        aligned["strategy_return"] = (
            aligned["position"] * aligned["underlying_return"] * self.leverage
            - turnover * self.spread_fraction
        ).clip(lower=-aligned["position"].abs())
        returns = aligned["strategy_return"].rename("returns")
        equity = (1 + returns).cumprod() * self.initial_capital
        aligned["equity"] = equity
        trades = self._build_trade_log(aligned)
        metrics = self._metrics(returns, equity, trades, None)
        return EventBacktestResult(aligned, returns, equity, trades, metrics)

    def run(
        self,
        market_id: str,
        ticker: str,
        prices: pd.DataFrame,
        store: SQLiteStore,
        *,
        source: str | None = None,
        resolved_outcome: int | None = None,
    ) -> EventBacktestResult:
        if not isinstance(prices.index, pd.DatetimeIndex):
            raise TypeError("Preisdaten benötigen einen DatetimeIndex.")
        if prices.empty or "Close" not in prices:
            raise ValueError("Preisdaten benötigen mindestens eine Close-Spalte.")
        if prices.index.has_duplicates or not prices.index.is_monotonic_increasing:
            raise ValueError("Preisdaten müssen eindeutige, aufsteigende Zeitstempel haben.")
        if prices["Close"].isna().any() or (prices["Close"] <= 0).any():
            raise ValueError("Schlusskurse müssen vollständig und positiv sein.")
        if resolved_outcome not in (None, 0, 1):
            raise ValueError("resolved_outcome muss 0, 1 oder None sein.")
        history = store.get_prediction_history(market_id, source=source)
        if not history:
            raise ValueError(f"Keine Prediction-Market-Historie für {market_id}.")

        market = pd.DataFrame(history)
        market["timestamp"] = pd.to_datetime(market["timestamp"], utc=True)
        left = prices.loc[:, ["Close"]].copy()
        left.index = pd.to_datetime(left.index, utc=True)
        left = left.rename_axis("timestamp").reset_index().sort_values("timestamp")
        aligned = pd.merge_asof(
            left,
            market.loc[:, ["timestamp", "probability"]].sort_values("timestamp"),
            on="timestamp",
            direction="backward",
            allow_exact_matches=True,
        ).set_index("timestamp")
        aligned.index = aligned.index.tz_convert(None)
        aligned["probability"] = aligned["probability"].ffill()
        aligned = aligned.dropna(subset=["probability"])
        if aligned.empty:
            raise ValueError("Keine Wahrscheinlichkeitsdaten vor oder während des Backtests.")

        divergence = aligned["probability"] - self.baseline_probability
        direction = divergence.map(
            lambda value: 1.0 if value >= self.divergence_threshold
            else -1.0 if value <= -self.divergence_threshold else 0.0
        )
        confidence = aligned["probability"].where(direction > 0, 1 - aligned["probability"])
        allocation = confidence.map(
            lambda probability: self.kelly_sizer.size_fraction(
                float(probability), self.win_loss_ratio
            )
        )
        target_position = direction * allocation
        aligned["divergence"] = divergence
        aligned["target_position"] = target_position
        aligned["position"] = target_position.shift(1).fillna(0.0)
        aligned["underlying_return"] = aligned["Close"].pct_change().fillna(0.0)
        turnover = aligned["position"].diff().abs().fillna(aligned["position"].abs())
        aligned["iv_crush_cost"] = (
            turnover * self.iv_crush_fraction
            if self.product_type == "warrant" else 0.0
        )
        aligned["strategy_return"] = (
            aligned["position"] * aligned["underlying_return"] * self.leverage
            - turnover * self.spread_fraction
            - aligned["iv_crush_cost"]
        )
        prior_exposure = aligned["position"].shift(1).abs().fillna(0.0)
        loss_limit = aligned["position"].abs().combine(prior_exposure, max)
        aligned["strategy_return"] = aligned["strategy_return"].clip(lower=-loss_limit)
        returns = aligned["strategy_return"].rename("returns")
        equity = (1 + returns).cumprod() * self.initial_capital
        aligned["equity"] = equity
        trades = self._build_trade_log(aligned)
        brier = (
            float(((aligned["probability"] - resolved_outcome) ** 2).mean())
            if resolved_outcome is not None else None
        )
        metrics = self._metrics(returns, equity, trades, brier)
        return EventBacktestResult(aligned, returns, equity, trades, metrics)

    def _build_trade_log(self, aligned: pd.DataFrame) -> pd.DataFrame:
        rows: list[dict] = []
        current: dict | None = None
        previous_position = 0.0
        for timestamp, row in aligned.iterrows():
            position = float(row["position"])
            if current is not None and position != previous_position:
                current["exit_timestamp"] = aligned.index[
                    max(0, aligned.index.get_loc(timestamp) - 1)
                ]
                current["exit_reason"] = "signal_reversal" if position else "signal_flat"
                current["pnl_fraction"] = current.pop("_equity_multiple") - 1.0
                current["pnl_eur"] = current["pnl_fraction"] * current["entry_equity"]
                rows.append(current)
                current = None
            if position:
                period_return = float(row["strategy_return"])
                if current is None:
                    prior_equity = (
                        float(aligned["equity"].shift(1).loc[timestamp])
                        if aligned.index.get_loc(timestamp) > 0 else self.initial_capital
                    )
                    current = {
                        "entry_timestamp": timestamp,
                        "direction": "long" if position > 0 else "short",
                        "position_fraction": abs(position),
                        "probability": float(row["probability"]),
                        "entry_equity": prior_equity,
                        "_equity_multiple": 1.0 + period_return,
                    }
                else:
                    current["_equity_multiple"] *= 1.0 + period_return
            previous_position = position
        if current is not None:
            current["exit_timestamp"] = aligned.index[-1]
            current["exit_reason"] = "end_of_data"
            current["pnl_fraction"] = current.pop("_equity_multiple") - 1.0
            current["pnl_eur"] = current["pnl_fraction"] * current["entry_equity"]
            rows.append(current)
        return pd.DataFrame(rows, columns=[
            "entry_timestamp", "exit_timestamp", "direction", "position_fraction",
            "probability", "entry_equity", "pnl_fraction", "pnl_eur", "exit_reason",
        ])

    def _metrics(
        self,
        returns: pd.Series,
        equity: pd.Series,
        trades: pd.DataFrame,
        brier_score: float | None,
    ) -> EventBacktestMetrics:
        total_return = float(equity.iloc[-1] / self.initial_capital - 1.0)
        years = len(returns) / self.periods_per_year
        ending_multiple = equity.iloc[-1] / self.initial_capital
        cagr = (
            max(-1.0, ending_multiple ** (1 / years) - 1)
            if years and ending_multiple > 0 else (-1.0 if years else 0.0)
        )
        volatility = returns.std(ddof=1)
        sharpe = (
            float(returns.mean() / volatility * math.sqrt(self.periods_per_year))
            if volatility and not math.isnan(volatility) else 0.0
        )
        downside = returns[returns < 0]
        downside_deviation = downside.std(ddof=1)
        sortino = (
            float(returns.mean() / downside_deviation * math.sqrt(self.periods_per_year))
            if len(downside) > 1 and downside_deviation and not math.isnan(downside_deviation)
            else 0.0
        )
        drawdown = equity / equity.cummax() - 1
        if trades.empty:
            win_rate, profit_factor = 0.0, 0.0
        else:
            pnl = trades["pnl_fraction"].astype(float)
            win_rate = float((pnl > 0).mean())
            losses = -pnl[pnl < 0].sum()
            profit_factor = float(pnl[pnl > 0].sum() / losses) if losses else float("inf")
        p_value = None
        if len(returns.dropna()) >= 2:
            p_value = HypothesisTester().sharpe_t_test(returns).p_value
        return EventBacktestMetrics(
            total_return, float(cagr), sharpe, sortino, float(drawdown.min()),
            win_rate, profit_factor, brier_score, p_value,
        )
