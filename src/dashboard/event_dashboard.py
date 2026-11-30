"""Ticker-centered prediction-market discovery and PIT backtesting views."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from execution.broker_interface import OrderInstruction, TradeRepublicManualBridge
from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.price_client import PriceClient
from quant_engine.black_scholes import black_scholes_greeks, simulate_iv_crush
from quant_engine.derivatives import TradeRepublicDerivative
from quant_engine.kelly_sizer import FractionalKellySizer
from strategy_layer.backtest_engine import EventDrivenBacktestEngine
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.prediction_options_strategy import PredictionOptionsStrategy


def render_event_dashboard() -> None:
    store = SQLiteStore()
    st.header("Prediction Markets | Ticker Discovery & Backtesting")
    ticker = st.text_input("Ticker / Underlying", "SPY", key="event_ticker")
    ticker = ticker.strip().upper()
    if not ticker:
        st.info("Gib einen Ticker ein, um Märkte zu entdecken oder einen Backtest zu starten.")
        return

    live_tab, backtest_tab, trade_tab = st.tabs(
        ["Live market discovery", "Historical PIT backtest", "Derivative trade plan"]
    )
    with live_tab:
        _render_live_discovery(store, ticker)
    with backtest_tab:
        _render_ticker_backtest(store, ticker)
    with trade_tab:
        _render_trade_plan(ticker)


def _render_live_discovery(store: SQLiteStore, ticker: str) -> None:
    st.subheader(f"Automatische Live-Suche für {ticker}")
    st.caption(
        "Durchsucht offene Polymarket- und Kalshi-Märkte, ordnet direkte, "
        "Wettbewerber- und Lieferketten-Bezüge zu und speichert Snapshots im PIT-Cache."
    )
    if st.button("DISCOVER LIVE MARKETS", type="primary", key="discover_ticker_markets"):
        try:
            with st.spinner("Öffentliche Prediction Markets werden durchsucht..."):
                signal = TickerMarketDiscoveryEngine(store).get_ticker_signal(ticker)
            st.session_state["event_live_signal"] = signal
            st.session_state["event_signal_ticker"] = ticker
        except (ConnectionError, requests.RequestException, TypeError, ValueError) as exc:
            st.error(f"Live-Marktsuche fehlgeschlagen: {exc}")

    signal = st.session_state.get("event_live_signal")
    if not signal or st.session_state.get("event_signal_ticker") != ticker:
        return
    score = signal["aggregate_score"]
    label = "Bullish" if score > 0 else "Bearish" if score < 0 else "Neutral"
    first, second, third = st.columns(3)
    first.metric("AGGREGATE SIGNAL", label, f"{score:+.3f}")
    second.metric("MATCHED MARKETS", len(signal["matched_markets"]))
    third.metric("AS OF (UTC)", signal["as_of_date"])
    if signal["matched_markets"]:
        st.dataframe(
            pd.DataFrame(signal["matched_markets"])[
                [
                    "source", "question", "relation", "probability",
                    "polarity_label", "weight_share", "contribution",
                ]
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Es wurden keine zuordenbaren Märkte mit aktueller Wahrscheinlichkeit gefunden.")


def _render_ticker_backtest(store: SQLiteStore, ticker: str) -> None:
    st.subheader("Ticker-Backtest mit strikt Point-in-Time Signalen")
    st.caption(
        "Beim Start werden offene und abgeschlossene passende Märkte samt täglicher "
        "Historie von beiden Anbietern geladen und lokal gecacht. Jeder Handelstag "
        "verwendet ausschließlich Daten, die zu diesem Zeitpunkt bereits verfügbar waren."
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
        with st.spinner("Markthistorien und Underlying-Kurse werden geladen..."):
            history_count = discovery.refresh_ticker_history(
                ticker,
                start.isoformat(),
                (end + timedelta(days=1)).isoformat(),
            )
            if history_count == 0:
                st.error(
                    "Für diesen Zeitraum wurden keine passenden historischen "
                    "Prediction-Market-Daten gefunden."
                )
                return
            prices = PriceClient().fetch_historical_prices(
                ticker,
                start_date=start.isoformat(),
                end_date=(end + timedelta(days=1)).isoformat(),
            )
            if prices is None or prices.empty:
                st.error(f"Keine Underlying-Kursdaten für {ticker} gefunden.")
                return
            result = EventDrivenBacktestEngine(
                initial_capital=capital,
                kelly_sizer=FractionalKellySizer(kelly_fraction, max_position),
                leverage=leverage,
                spread_fraction=spread_bps / 10_000,
            ).run_ticker(ticker, prices, discovery, threshold=threshold)
    except (ConnectionError, requests.RequestException, TypeError, ValueError) as exc:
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
    st.plotly_chart(figure, use_container_width=True)
    st.line_chart(result.aligned_data["aggregate_score"])
    st.subheader("Trades")
    st.dataframe(result.trades, use_container_width=True, hide_index=True)
    st.subheader("Markets at final backtest timestamp")
    final_markets = result.aligned_data["matched_markets"].iloc[-1]
    if final_markets:
        st.dataframe(pd.DataFrame(final_markets), use_container_width=True, hide_index=True)
    else:
        st.info("Am letzten Backtest-Zeitpunkt lag kein gültiger PIT-Marktsnapshot vor.")


def _render_trade_plan(ticker: str) -> None:
    st.subheader("Optionsschein- / Knock-Out-Plan")
    live_signal = st.session_state.get("event_live_signal")
    backtest_signal = st.session_state.get("event_backtest_signal")
    score = None
    if live_signal and st.session_state.get("event_signal_ticker") == ticker:
        score = float(live_signal["aggregate_score"])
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
        signal = PredictionOptionsStrategy().generate_from_ticker_score(
            score, volatility, spot=spot, strike=strike,
            time_to_expiry=days / 365, rate=rate,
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
            0.5 + abs(score) / 2, 1.0, capital
        )
        metrics = st.columns(4)
        metrics[0].metric("DIRECTION", signal.direction.upper())
        metrics[1].metric("PRODUCT", signal.product_type or "N/A")
        metrics[2].metric("DELTA", f"{greeks.delta:.3f}")
        metrics[3].metric("KELLY SIZE", f"€{allocation:,.2f}")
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
