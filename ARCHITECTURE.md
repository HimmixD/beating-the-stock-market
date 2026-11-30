# Architecture Overview

Quantitative stock analysis project with a point-in-time (PIT) data layer.

## Directory Layout

```
src/pit_layer/         # Core PIT data layer
  cache/               # SQLite persistence (SQLiteStore)
  clients/             # External API clients (SEC, OpenBB, yfinance, prediction markets)
  providers/           # Data-fetching + PIT logic
    insider_provider.py # SEC Form 3/4/5 and ownership context
  router.py            # Entry point: PitRouter
  utils.py             # Concept name mapping for SEC XBRL tags
tests/                 # Unit and integration tests
scripts/               # Explicit usage examples
quant_engine/          # Black-Scholes, derivative estimates and capped Kelly sizing
strategy_layer/        # Daily/event backtesting, strategies, risk and statistics
execution/             # Broker-neutral order model and manual Trade Republic bridge
dashboard/             # Daily and prediction-market Streamlit views
```

## Data Flow

1. `PitRouter.get_value(ticker, concept, year, period, as_of_date)` routes the request.
2. US tickers (no exchange suffix / no dot) go to `SecProvider`.
3. Non-US tickers go to `GlobalProvider` (OpenBB/yfinance).
4. Each provider fetches data, normalizes it, and writes it to `SQLiteStore`.
5. `SQLiteStore.get_pit_value(...)` returns the newest row with `accepted <= as_of_date`.
6. Without `as_of_date`, the latest value is returned and flagged as look-ahead warning.

## Key Components

| File | Responsibility |
|------|----------------|
| `router.py` | Ticker classification, request routing |
| `providers/sec_provider.py` | SEC companyfacts, CIK lookup, concept mapping |
| `providers/insider_provider.py` | SEC Form 3/4/5 normalization and explainable signals |
| `providers/global_provider.py` | OpenBB/yfinance fundamentals for non-US tickers |
| `providers/actions_provider.py` | Stock splits via yfinance |
| `cache/sqlite_store.py` | SQLite schema, PIT filter, splits cache |
| `clients/sec_client.py` | Rate-limited SEC API client |
| `clients/openbb_client.py` | OpenBB wrapper |
| `clients/price_client.py` | yfinance OHLCV + splits |
| `clients/polymarket_client.py` | Gamma metadata + CLOB probability history |
| `clients/kalshi_client.py` | Public markets + candlestick probabilities |
| `strategy_layer/backtest_engine.py` | Event history aligned backward to prices |
| `quant_engine/black_scholes.py` | BSM pricing, Greeks, IV solver and IV-crush scenario |
| `quant_engine/kelly_sizer.py` | Fractional Kelly with a hard allocation cap |
| `execution/broker_interface.py` | Broker-neutral instruction and manual TR payload |
| `utils.py` | `SEC_CONCEPT_MAP` for XBRL → friendly concept names |

## Conventions

- All tickers are upper-cased before lookup.
- Concepts are lower-case on input and mapped to SEC XBRL tag names.
- `database.db` is a local SQLite file; it must not be committed.
- SEC facts retain reporting period dates separately from filing availability.
- Global fundamentals are only cached when a publication/filing date is supplied;
  a period end date is never treated as a PIT availability date.
- Insider transactions retain `transaction_date` separately from SEC filing
  `available_date`, enabling delayed PIT backtests. 13D/G and 13F are ownership
  context filings, not direct Form-4 transaction prices.
- SEC does not establish a person's origin or politician/influencer status.
  `InsiderProvider.set_person_profile()` is the explicit reviewed enrichment
  point; role-based influence scores are only a transparent starting heuristic.
- `pytest` is the test runner; network tests require `SEC_USER_AGENT` in `.env`.

## Event-driven prediction markets

The event dashboard is ticker-centered. Live discovery paginates both public
providers, resolves direct/competitor/supply-chain entities, classifies YES
outcome polarity, and caches market metadata, links, and probability snapshots.
Ticker backtests refresh matching open and settled markets and daily histories
before execution. `ticker_market_links` includes the provider in its key so
markets with identical provider-local IDs do not collide. PIT queries exclude
markets created after the timestamp and select only the latest probability at
or before it; positions are delayed by one bar. Fractional Kelly position sizes
are capped. Retail derivative prices are estimates, not broker quotes.

The Streamlit app retains its daily research tab and adds an event backtest and
live manual order assistant:

```text
streamlit run app.py
```
