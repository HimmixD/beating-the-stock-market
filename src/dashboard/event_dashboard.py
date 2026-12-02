"""Ticker-centered prediction-market discovery and PIT backtesting views."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from execution.broker_interface import OrderInstruction, TradeRepublicManualBridge
from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.price_client import PriceClient
from quant_engine.black_scholes import black_scholes_greeks, simulate_iv_crush
from quant_engine.calibration import ProbabilityCalibrator
from quant_engine.derivatives import TradeRepublicDerivative
from quant_engine.kelly_sizer import FractionalKellySizer
from strategy_layer.backtesting.engine import EventDrivenBacktestEngine
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.prediction_options_strategy import PredictionOptionsStrategy
from strategy_layer.sp500_universe import (
    SP500_ALIASES,
    SP500_LIQUID_CORE,
    SP500OpportunityScanner,
    open_market_rows,
)


@st.cache_data(ttl=30, max_entries=100)
def _cached_ticker_signal(db_path: str, ticker: str) -> dict:
    store = SQLiteStore(db_path)
    return TickerMarketDiscoveryEngine(store).get_ticker_signal(ticker)


@st.cache_data(ttl=30, max_entries=4)
def _cached_sp500_scan(db_path: str) -> list[dict]:
    discovery = TickerMarketDiscoveryEngine(SQLiteStore(db_path))
    return SP500OpportunityScanner().scan(discovery)


@st.cache_data(ttl=30, max_entries=4)
def _latest_market_sync(db_path: str) -> dict | None:
    return SQLiteStore(db_path).get_latest_market_sync()


def render_event_dashboard() -> None:
    store = SQLiteStore()
    st.header("Prediction Markets | Ticker Discovery & Backtesting")
    ticker = st.selectbox(
        "S&P 500 ticker",
        SP500_LIQUID_CORE,
        index=0,
        key="event_ticker",
    )
    live_tab, scanner_tab, backtest_tab, trade_tab = st.tabs([
        "Cached market discovery",
        "S&P 500 Opportunity Scanner",
        "Historical PIT backtest",
        "Derivative trade plan",
    ])
    with live_tab:
        cached_signal = _render_live_discovery(store, ticker)
    with scanner_tab:
        _render_sp500_scanner(store)
    with backtest_tab:
        _render_ticker_backtest(store, ticker)
    with trade_tab:
        _render_trade_plan(ticker, cached_signal)


def _render_live_discovery(store: SQLiteStore, ticker: str) -> dict:
    st.subheader(f"Prediction Markets im Cache: {ticker}")
    st.caption(
        "Tickerwechsel und Filter lesen ausschließlich aus SQLite. Live-APIs werden "
        "nur über den expliziten Cache-Sync aufgerufen."
    )
    if st.button(
        "🔄 Prediction Markets aktualisieren (Cache Sync)",
        type="primary",
        key="sync_prediction_markets",
    ):
        discovery = TickerMarketDiscoveryEngine(store)
        with st.status("Prediction-Market-Cache wird aktualisiert …", expanded=True) as status:
            progress_bar = st.progress(0.0, text="Sync wird vorbereitet")

            def report_progress(
                completed: int, total: int, message: str, found: int
            ) -> None:
                ratio = min(max(completed / max(total, 1), 0.0), 1.0)
                progress_bar.progress(
                    ratio, text=f"{message} — {found} Märkte erfasst"
                )
                status.write(f"{message} — {found} Märkte erfasst")

            try:
                result = discovery.sync_live_markets(
                    progress_callback=report_progress
                )
                status.update(
                    label="Prediction-Market-Cache aktualisiert",
                    state="complete",
                    expanded=False,
                )
                st.success(
                    f"{result['markets_seen']} Märkte geprüft, "
                    f"{result['markets_cached']} watchlist-relevante Märkte "
                    f"und {result['snapshots_cached']} Snapshots gecacht."
                )
            except (
                ConnectionError, OSError, requests.RequestException,
                sqlite3.Error, TypeError, ValueError,
            ) as exc:
                status.update(
                    label="Cache-Sync fehlgeschlagen", state="error", expanded=True
                )
                st.error(f"Prediction-Market-Sync fehlgeschlagen: {exc}")
            finally:
                _clear_dashboard_caches()

    signal = _cached_ticker_signal(store.db_path, ticker)
    now = datetime.now(timezone.utc).isoformat()
    markets = open_market_rows(signal.get("matched_markets", []), now)
    signal["matched_markets"] = markets
    total_weight = sum(float(market.get("weight") or 0.0) for market in markets)
    score = (
        sum(float(market.get("contribution") or 0.0) for market in markets)
        / total_weight
        if total_weight else 0.0
    )
    if total_weight:
        for market in markets:
            market["weight_share"] = float(market.get("weight") or 0.0) / total_weight
    signal["aggregate_score"] = score
    label = "Bullish" if score > 0 else "Bearish" if score < 0 else "Neutral"
    latest_sync = _latest_market_sync(store.db_path)
    first, second, third = st.columns(3)
    first.metric("AGGREGATE SIGNAL", label, f"{score:+.3f}")
    second.metric("OPEN MATCHED MARKETS", len(markets))
    third.metric(
        "LAST CACHE SYNC",
        latest_sync["synced_at"] if latest_sync else "Noch nie",
    )
    if signal["matched_markets"]:
        calibrator = ProbabilityCalibrator()
        market_rows = pd.DataFrame(signal["matched_markets"])
        market_rows["p_cal"] = market_rows["probability"].map(calibrator.calibrate)
        st.dataframe(
            market_rows[
                [
                    "source", "question", "relation", "probability", "p_cal",
                    "polarity_label", "weight_share", "contribution",
                ]
            ],
            width="stretch",
            hide_index=True,
            alt=f"Offene Prediction Markets für {ticker} aus dem lokalen Cache",
        )
    else:
        keywords = ", ".join(SP500_ALIASES[ticker])
        last_sync = latest_sync["synced_at"] if latest_sync else "Noch kein Cache-Sync"
        st.info(
            f"Keine offenen Märkte für {ticker} im Cache. Gefundene Keywords: "
            f"[{keywords}]. Letzter Cache-Sync: {last_sync}."
        )
    return signal


def _clear_dashboard_caches() -> None:
    _cached_ticker_signal.clear()
    _cached_sp500_scan.clear()
    _latest_market_sync.clear()


def _render_sp500_scanner(store: SQLiteStore) -> None:
    st.subheader("Cache-basierter Opportunity-Scan")
    st.caption(
        "Prüft die kuratierte Liquid-Core-Watchlist ausschließlich gegen PIT-Snapshots "
        "in SQLite; es werden keine externen Requests gestartet."
    )
    if st.button("S&P 500 Opportunity Scanner starten", key="run_sp500_scanner"):
        st.session_state["sp500_scanner_results"] = _cached_sp500_scan(store.db_path)
    results = st.session_state.get("sp500_scanner_results")
    if results is None:
        st.info("Starte den Scan, um die gecachten Märkte aller Core-Ticker zu vergleichen.")
        return
    st.dataframe(
        pd.DataFrame(results),
        width="stretch",
        hide_index=True,
        alt="Prediction-Market-Opportunities der S&P 500 Liquid-Core-Ticker",
    )


def _render_ticker_backtest(store: SQLiteStore, ticker: str) -> None:
    st.subheader("Ticker-Backtest mit strikt Point-in-Time Signalen")
    st.caption(
        "Der explizite Backtest lädt maximal 10 passende Markthistorien (je Request "
        "höchstens 8 Sekunden) und Underlying-Kurse. Jeder Handelstag verwendet "
        "ausschließlich Daten, die zu diesem Zeitpunkt bereits verfügbar waren."
    )
    first, second, third = st.columns(3)
    start = first.date_input(
        "Start date", date.today() - timedelta(days=365 * 3), key="ticker_backtest_start"
    )
    end = second.date_input("End date", date.today(), key="ticker_backtest_end")
    capital = third.number_input(
        "Start capital (€)", min_value=100.0, value=10_000.0, step=500.0,
        key="ticker_backtest_capital",
    )
    fourth, fifth, sixth = st.columns(3)
    kelly_fraction = fourth.slider(
        "Fractional Kelly", 0.1, 1.0, 0.25, 0.05, key="ticker_backtest_kelly"
    )
    max_position = fifth.slider(
        "Maximum position", 0.01, 0.10, 0.05, 0.01, key="ticker_backtest_cap"
    )
    threshold = sixth.slider(
        "Minimum signal strength", 0.0, 0.9, 0.35, 0.05,
        key="ticker_backtest_threshold",
    )
    seventh, eighth = st.columns(2)
    leverage = seventh.slider(
        "Underlying leverage", 1.0, 10.0, 2.0, 0.5,
        key="ticker_backtest_leverage",
    )
    spread_bps = eighth.number_input(
        "Spread + costs (bps)", min_value=0.0, value=20.0,
        key="ticker_backtest_spread",
    )
    if not st.button("RUN TICKER BACKTEST", type="primary", key="run_ticker_backtest"):
        return
    if start >= end:
        st.error("Startdatum muss vor dem Enddatum liegen.")
        return

    discovery = TickerMarketDiscoveryEngine(store)
    try:
        with st.status(
            "PIT-Markthistorien und Underlying-Kurse werden geladen …",
            expanded=True,
        ) as status:
            progress_bar = st.progress(0.0, text="Historien-Sync wird vorbereitet")

            def report_progress(
                completed: int, total: int, message: str, found: int
            ) -> None:
                ratio = min(max(completed / max(total, 1), 0.0), 1.0)
                progress_bar.progress(
                    ratio, text=f"{message} — {found} Snapshots"
                )
                status.write(f"{message} — {found} Snapshots")

            history_count = discovery.refresh_ticker_history(
                ticker,
                start.isoformat(),
                (end + timedelta(days=1)).isoformat(),
                progress_callback=report_progress,
            )
            _clear_dashboard_caches()
            if history_count == 0:
                status.update(
                    label="Keine Historien im gewählten Zeitraum gefunden",
                    state="error",
                    expanded=True,
                )
                st.error(
                    "Für diesen Zeitraum wurden keine passenden historischen "
                    "Prediction-Market-Daten gefunden."
                )
                return
            status.write(f"{history_count} PIT-Snapshots gecacht; Kurse werden geladen.")
            prices = PriceClient().fetch_historical_prices(
                ticker,
                start_date=start.isoformat(),
                end_date=(end + timedelta(days=1)).isoformat(),
            )
            if prices is None or prices.empty:
                status.update(
                    label="Underlying-Kurse nicht verfügbar",
                    state="error",
                    expanded=True,
                )
                st.error(f"Keine Underlying-Kursdaten für {ticker} gefunden.")
                return
            result = EventDrivenBacktestEngine(
                initial_capital=capital,
                kelly_sizer=FractionalKellySizer(kelly_fraction, max_position),
                leverage=leverage,
                spread_fraction=spread_bps / 10_000,
            ).run_ticker(ticker, prices, discovery, threshold=threshold)
            status.update(
                label="PIT-Backtest abgeschlossen", state="complete", expanded=False
            )
    except (
        ConnectionError, OSError, requests.RequestException, sqlite3.Error,
        TypeError, ValueError,
    ) as exc:
        st.error(f"Ticker-Backtest fehlgeschlagen: {exc}")
        return

    st.session_state["event_backtest_signal"] = (
        ticker, float(result.aligned_data["aggregate_score"].iloc[-1])
    )
    metrics = result.metrics
    cards = st.columns(4)
    cards[0].metric("TOTAL RETURN", f"{metrics.total_return:.2%}")
    cards[1].metric("SHARPE", f"{metrics.sharpe_ratio:.2f}")
    cards[2].metric("MAX DRAWDOWN", f"{metrics.max_drawdown:.2%}")
    cards[3].metric("WIN RATE", f"{metrics.win_rate:.2%}")
    figure = go.Figure()
    figure.add_trace(go.Scatter(
        x=result.equity.index, y=result.equity, name="Strategy equity"
    ))
    benchmark = result.aligned_data["Close"] / result.aligned_data["Close"].iloc[0] * capital
    figure.add_trace(go.Scatter(x=benchmark.index, y=benchmark, name="Buy & hold"))
    figure.update_layout(title="Equity curve", template="plotly_dark", yaxis_title="€")
    st.plotly_chart(figure, width="stretch")
    st.line_chart(result.aligned_data["aggregate_score"])
    st.subheader("Trades")
    st.dataframe(
        result.trades, width="stretch", hide_index=True, alt="Ticker-Backtest-Trades"
    )
    st.subheader("Markets at final backtest timestamp")
    final_markets = result.aligned_data["matched_markets"].iloc[-1]
    if final_markets:
        st.dataframe(
            pd.DataFrame(final_markets),
            width="stretch",
            hide_index=True,
            alt="Prediction Markets am letzten Backtest-Zeitpunkt",
        )
    else:
        st.info("Am letzten Backtest-Zeitpunkt lag kein gültiger PIT-Marktsnapshot vor.")


def _render_trade_plan(ticker: str, cached_signal: dict) -> None:
    st.subheader("Optionsschein- / Knock-Out-Plan")
    backtest_signal = st.session_state.get("event_backtest_signal")
    score = None
    if cached_signal and cached_signal.get("matched_markets"):
        score = float(cached_signal["aggregate_score"])
    elif backtest_signal and backtest_signal[0] == ticker:
        score = backtest_signal[1]
    if score is None:
        st.info("Führe zuerst eine Live-Marktsuche oder einen Ticker-Backtest aus.")
        return

    st.metric("Ticker signal", f"{score:+.3f}")
    first, second, third = st.columns(3)
    spot = first.number_input("Underlying price", min_value=0.01, value=100.0, key="plan_spot")
    strike = second.number_input("Strike / KO barrier", min_value=0.01, value=100.0, key="plan_strike")
    days = third.number_input("Days to expiry", min_value=1, value=60, key="plan_days")
    fourth, fifth, sixth = st.columns(3)
    volatility = fourth.number_input(
        "Implied volatility", min_value=0.01, max_value=5.0, value=0.4,
        key="plan_volatility",
    )
    rate = fifth.number_input("Risk-free rate", min_value=-0.1, max_value=1.0, value=0.03, key="plan_rate")
    iv_crush = sixth.slider("Event IV crush (%)", 0, 100, 30, 5, key="plan_iv_crush")
    capital = st.number_input("Portfolio (€)", min_value=100.0, value=10_000.0, key="plan_capital")
    try:
        raw_probability = 0.5 + score / 2
        calibrated_probability = ProbabilityCalibrator().calibrate(raw_probability)
        sizing_probability = (
            calibrated_probability if score >= 0 else 1 - calibrated_probability
        )
        signal = PredictionOptionsStrategy().generate_from_ticker_score(
            score, volatility, spot=spot, strike=strike,
            time_to_expiry=days / 365, rate=rate,
            p_calibrated=calibrated_probability,
        )
        if signal.direction == "flat":
            st.info("Kein Trade: Die tickerbasierte Abweichung unterschreitet die Signalschwelle.")
            return
        option_type = signal.option_type or "call"
        greeks = black_scholes_greeks(
            spot, strike, days / 365, rate, volatility, option_type
        )
        derivative = TradeRepublicDerivative(
            product_type=signal.product_type or "warrant",
            direction=signal.direction,
            spot=spot,
            strike_or_barrier=strike,
            time_to_expiry=days / 365,
            volatility=volatility,
            rate=rate,
        )
        estimate = derivative.estimate()
        allocation = FractionalKellySizer().position_eur(
            0.5 + abs(score) / 2,
            1.0,
            capital,
            p_calibrated=sizing_probability,
        )
        metrics = st.columns(4)
        metrics[0].metric("DIRECTION", signal.direction.upper())
        metrics[1].metric("PRODUCT", signal.product_type or "N/A")
        metrics[2].metric("DELTA", f"{greeks.delta:.3f}")
        metrics[3].metric("KELLY SIZE", f"€{allocation:,.2f}")
        st.caption(
            f"Raw probability: {raw_probability:.3f}; "
            f"calibrated probability: {calibrated_probability:.3f}"
        )
        st.write(
            f"Modellpreis: €{estimate.estimated_market_price:.4f}; "
            f"geschätzter Hebel: {estimate.effective_leverage:.2f}x. "
            f"{signal.reason}"
        )
        if signal.product_type == "warrant":
            crush = simulate_iv_crush(
                spot, strike, days / 365, rate, volatility,
                iv_crush / 100, option_type,
            )
            st.warning(
                f"Modellierter IV-Crush-Verlust: {crush.loss_fraction:.1%}; "
                f"Modellwert nach Event: €{crush.post_event_price:.4f}."
            )
        bridge = TradeRepublicManualBridge()
        order = bridge.create_order(OrderInstruction(
            underlying=ticker,
            direction=signal.direction,
            product_type=signal.product_type or "warrant",
            target_leverage=(
                estimate.effective_leverage
                if estimate.effective_leverage != float("inf") else 0.01
            ),
            strike_or_barrier=strike,
            position_size_eur=allocation,
        ))
        st.subheader("Trade Republic manual order plan")
        st.json(order)
    except (TypeError, ValueError) as exc:
        st.error(f"Trade-Plan konnte nicht berechnet werden: {exc}")
