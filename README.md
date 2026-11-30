## Quant Layer

The strategy layer is deliberately separate from `PriceClient` and consumes daily
OHLC data through a small strategy protocol:

```text
src/
  pit_layer/
    cache/sqlite_store.py             # PIT cache, including market_observations
    providers/
      macro_provider.py               # FRED (vintages) and DXY
      sentiment_provider.py           # yfinance news and baseline score
  strategy_layer/
    backtesting/engine.py             # delayed-signal daily engine
    risk/position_sizer.py            # fractional Kelly (half-Kelly default)
    risk/regime_filter.py             # DXY/rate regime gating
    strategies/templates.py           # overnight, stat-arb, noise bands
    statistics.py                     # t-test and walk-forward evaluation
tests/
  test_macro_provider.py
  test_backtest_engine.py
  test_quant_support.py
```

`MacroProvider` stores `available_date` separately from the observation date.
With a `FRED_API_KEY`, FRED realtime vintages are used. Without a key, the
public CSV endpoint is supported for exploration only; it does not provide
historical release vintages and must not be used for a strict PIT study.
Backtests shift generated signals by one daily bar to prevent same-bar
look-ahead and apply turnover costs.

## PIT guarantees and limitations

- SEC facts use the filing availability timestamp and preserve reporting
  `start_date`/`end_date`.
- Global fundamentals are accepted only when the upstream record includes a
  publication or filing date. A reporting-period end date is never treated as
  a release date.
- A request with `as_of_date` is PIT-filtered; a request without it is an
  explicitly flagged latest snapshot.
- `database.db` is a local cache and is ignored by Git. It is recreated by
  `SQLiteStore`.
- Network-backed tests should be run explicitly; the default suite includes
  deterministic unit tests and the existing integration coverage.

## Dashboard

Start the local Bloomberg-inspired research terminal with:

```text
streamlit run app.py
```

The dashboard includes the existing daily backtest and a ticker-centered
prediction-market view. Enter a ticker to discover open Polymarket and Kalshi
markets, classify direct/competitor/supply-chain effects, and cache live
snapshots. The ticker backtest automatically discovers open and settled
markets, downloads daily probability history plus underlying prices, and stores
the data locally. Its PIT signals only use markets created and probability
snapshots available by each price timestamp; positions are delayed one bar and
Fractional Kelly sizing is capped. The derivative tab offers a directional
Trade Republic manual order plan; modeled derivative prices are estimates, not
executable quotes.

## SEC insider data

`PitRouter.get_insider_trades()` loads SEC EDGAR Form 3/4/5 filings and keeps
the filing date as `available_date`, so `as_of_date` queries cannot see future
filings. `get_insider_signal()` aggregates coded purchases (`P`/`A`) from
profiles with an explicitly assigned `influence_score`. SEC does not provide a
reliable politician/influencer classification or personal origin; those fields
must be supplied by a reviewed profile integration via
`InsiderProvider.set_person_profile()`. 13D/G and 13F are ownership/context
filings, not direct transaction prices, and are therefore not presented as
Form-4 trade values.