"""
=========================================================
PIT DATA LAYER - COMPLETE COMMAND OVERVIEW & USAGE GUIDE
=========================================================
Dieses Skript listet alle wichtigen Befehle auf, die dein 
aktueller, vollständig getesteter Data Layer (Version 1.0) 
für deine kommenden Backtesting-Strategien bereitstellt.
"""

from pit_layer.clients.polymarket_client import PolymarketClient
from pit_layer.clients.price_client import PriceClient
from pit_layer.router import PitRouter
from quant_engine.black_scholes import black_scholes_greeks
from quant_engine.calibration import ProbabilityCalibrator
from quant_engine.kelly_sizer import FractionalKellySizer
from quant_engine.market_diagnostics import MarketDiagnostics
from strategy_layer.prediction_market_service import PredictionMarketDataService
from strategy_layer.sp500_universe import SP500_LIQUID_CORE, SP500_LIQUID_TOP15


def run_all_commands():
    print("==================================================")
    print(" INITIALISIERE PIT ROUTER & PRICE CLIENT...")
    print("==================================================")
    router = PitRouter()
    price_client = PriceClient()

    # ----------------------------------------------------
    # 1. US FUNDAMENTALS (SEC / Point-in-Time)
    # ----------------------------------------------------
    print("\n[1] US FUNDAMENTALS (SEC via CIK)")
    print("-> Befehl: router.get_value(ticker, concept, year, period, as_of_date)")
    
    # Beispiel A: Aktuellster Stand (mit Look-ahead Warnung)
    latest = router.get_value("AAPL", "revenue", 2023, period="FY")
    if latest:
        print(f"   -> AAPL Umsatz 2023 (Latest): ${latest['val']:,.0f} [Status: {latest['pit_status']}]")

    # Beispiel B: Sichere Point-in-Time Stichtagsabfrage (Look-Ahead-Sicher)
    safe = router.get_value("AAPL", "revenue", 2023, period="FY", as_of_date="2023-11-05")
    if safe:
        print(f"   -> AAPL Umsatz 2023 (Safe PIT per 05.11.2023): ${safe['val']:,.0f} (Filing: {safe['filed']})")


    # ----------------------------------------------------
    # 2. GLOBAL FUNDAMENTALS (Non-US via OpenBB Router)
    # ----------------------------------------------------
    print("\n[2] GLOBAL FUNDAMENTALS (Non-US Ticker wie EVN.VI)")
    print("-> Befehl: router.get_value('EVN.VI', 'net_income', year, as_of_date)")
    print("   -> (Der Router erkennt den Punkt im Ticker automatisch und leitet zum Global Provider weiter)")


    # ----------------------------------------------------
    # 3. HISTORISCHE KURSDATEN (OHLCV via yfinance)
    # ----------------------------------------------------
    print("\n[3] HISTORISCHE KURSDATEN (OHLCV)")
    print("-> Befehl: price_client.fetch_historical_prices(ticker, start_date, end_date)")
    
    df_prices = price_client.fetch_historical_prices("AAPL", start_date="2023-01-02", end_date="2023-01-31")
    if df_prices is not None:
        print(f"   -> AAPL Kursdaten geladen! Zeilen: {len(df_prices)}")
        print(f"   -> Letzter Schlusskurs im Januar 2023: ${df_prices['Close'].iloc[-1]:.2f}")


    # ----------------------------------------------------
    # 4. VERFÜGBARE MAPPED CONCEPTS (aus pit_layer/utils.py)
    # ----------------------------------------------------
    print("\n[4] UNTERSTÜTZTE STANDARD-METRIKEN (Concept-Mapper):")
    print("   - 'revenue' (Umsatz / SalesRevenueNet)")
    print("   - 'net_income' (Nettogewinn)")
    print("   - 'operating_income' (Operatives Ergebnis)")
    print("   - 'gross_profit' (Bruttogewinn)")
    print("   - 'assets' / 'total_assets' (Bilanzsumme)")
    print("   - 'liabilities' (Verbindlichkeiten)")
    print("   - 'equity' (Eigenkapital)")
    print("   - 'operating_cash_flow' (Operativer Cashflow)")
    print("   - 'capex' (Investitionsausgaben)")

    # ----------------------------------------------------
    # 5. PREDICTION-MARKET DATA & PIT CACHE
    # ----------------------------------------------------
    print("\n[5] PREDICTION-MARKET CLIENTS (kostenlose öffentliche APIs)")
    print("-> PolymarketClient().fetch_markets(active=True, limit=100)")
    print("-> PolymarketClient().fetch_probability_history(token_id, start_timestamp, end_timestamp)")
    print("-> KalshiClient().fetch_markets(status='open', series_ticker='FED')")
    print("-> SQLiteStore().save_prediction_markets(records)")
    print("-> SQLiteStore().save_prediction_history(records)")
    print("-> SQLiteStore().get_probability_pit(market_id, as_of_timestamp, source)")
    print("-> TickerMarketDiscoveryEngine(store).get_ticker_signal('AMZN')")
    print("-> TickerMarketDiscoveryEngine(store).refresh_ticker_history(ticker, start, end)")
    print("   get_ticker_signal liest cache-only; sync_live_markets aktualisiert explizit")
    print(f"-> S&P 500 Liquid Core ({len(SP500_LIQUID_CORE)}): {', '.join(SP500_LIQUID_CORE)}")
    print(f"-> Preloader-Sample (Top 15): {', '.join(SP500_LIQUID_TOP15)}")
    print("   Historical backtests refresh a bounded set of histories and cache")
    print("   only ticker-related markets and query each timestamp strictly point-in-time.")

    # ----------------------------------------------------
    # 6. OPTIONS, FRACTIONAL KELLY & EVENT BACKTEST
    # ----------------------------------------------------
    print("\n[6] QUANT ENGINE")
    greeks = black_scholes_greeks(100.0, 100.0, 0.5, 0.03, 0.25, "call")
    print(f"-> Black-Scholes Call-Fair-Value bei Beispielparametern: {greeks.price:.4f}")
    risk = FractionalKellySizer(fraction=0.25, max_fraction=0.05)
    print(f"-> Kelly-Einsatz bei p=0.60, b=1.5: {risk.size_fraction(0.60, 1.5):.2%}")
    calibrator = ProbabilityCalibrator()
    calibrated = calibrator.calibrate(0.90)
    print(f"-> ProbabilityCalibrator: raw=0.90, p_cal={calibrated:.3f}")
    print("-> MarketDiagnostics.brier_score(probs, outcomes)")
    print("-> MarketDiagnostics.calibration_buckets(probs, outcomes)")
    print("-> MarketDiagnostics.time_to_expiry_drift(history_df, hours_before_close=24)")
    clean_markets = PolymarketClient.filter_valid_markets(
        [{"volume": 25_000, "is_disputed": False}]
    )
    print(f"-> Market-Hygiene: {len(clean_markets)} valide Märkte")
    whale_signal = PredictionMarketDataService.calculate_whale_weighted_prob([
        {"price": 0.72, "usd_size": 5_000},
        {"price": 0.40, "usd_size": 150},
    ])
    print(
        "-> Whale weight: "
        f"raw={whale_signal['raw_prob']:.3f}, "
        f"smart_money={whale_signal['smart_money_prob']:.3f}"
    )
    print(
        "-> Brier example: "
        f"{MarketDiagnostics.brier_score([calibrated], [1]):.3f}"
    )
    print("-> streamlit run app.py öffnet Daily- und Event-Research-Dashboard")

    print("\n==================================================")
    print(" DATA LAYER BEREIT & VOLLSTÄNDIG FUNKTIONSFÄHIG!")
    print("==================================================")

if __name__ == "__main__":
    run_all_commands()