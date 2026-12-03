from __future__ import annotations

import pytest

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient
from pit_layer.providers.sec_provider import SecProvider
from pit_layer.utils import get_possible_concepts
from strategy_layer.market_discovery import TickerMarketDiscoveryEngine
from strategy_layer.sp500_universe import (
    SP500_LIQUID_CORE,
    SP500_LIQUID_TOP15,
    SP500OpportunityScanner,
)


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        return self.responses.pop(0)


def _polymarket_rows(offset):
    return [{
        "conditionId": f"condition-{offset + index}",
        "question": f"Will Apple event {offset + index} happen?",
        "volume": 20_000,
        "outcomePrices": '["0.6", "0.4"]',
        "clobTokenIds": '["yes", "no"]',
    } for index in range(100)]


def test_market_clients_have_hard_page_and_request_timeout_limits():
    poly_session = FakeSession([
        FakeResponse(_polymarket_rows(0)),
        FakeResponse(_polymarket_rows(100)),
        FakeResponse(_polymarket_rows(200)),
    ])
    poly = PolymarketClient(
        session=poly_session,
        timeout=30,
        max_retries=1,
        sleep=lambda _: None,
    )
    poly_markets = poly.fetch_all_markets(
        include_closed=False, page_size=500, max_pages=50
    )

    kalshi_rows = [{
        "ticker": f"EVENT-{index}",
        "title": f"Event {index}",
        "last_price": 55,
    } for index in range(100)]
    kalshi_session = FakeSession([
        FakeResponse({"markets": kalshi_rows, "cursor": "repeated-cursor"}),
        FakeResponse({"markets": kalshi_rows, "cursor": "repeated-cursor"}),
    ])
    kalshi = KalshiClient(
        session=kalshi_session,
        timeout=30,
        max_retries=1,
        sleep=lambda _: None,
    )
    kalshi_markets = kalshi.fetch_all_markets(
        include_closed=False, page_size=500, max_pages=50
    )

    assert len(poly_markets) == 300
    assert len(poly_session.calls) == 3
    assert all(call[2] == 8 for call in poly_session.calls)
    assert poly.gamma.timeout == poly.clob.timeout == 8
    assert len(kalshi_markets) == 100
    assert len(kalshi_session.calls) == 2
    assert all(call[2] == 8 for call in kalshi_session.calls)


def test_discovery_reads_cache_without_fetching_live_clients(tmp_path):
    class NoLiveFetch:
        def fetch_all_markets(self, *args, **kwargs):
            raise AssertionError("Cache reads must not trigger external requests")

    store = SQLiteStore(str(tmp_path / "cache-first.db"))
    engine = TickerMarketDiscoveryEngine(
        store,
        polymarket_client=NoLiveFetch(),
        kalshi_client=NoLiveFetch(),
    )

    signal = engine.get_ticker_signal("AAPL")

    assert signal["mode"] == "cache"
    assert signal["matched_markets"] == []


def test_cache_sync_persists_only_watchlist_matches_and_records_sync(tmp_path):
    class FakeMarketClient:
        def __init__(self, source, markets):
            self.source = source
            self.markets = markets

        def fetch_all_markets(self, include_closed=False):
            assert include_closed is False
            return self.markets

        @staticmethod
        def filter_valid_markets(markets):
            return [
                market for market in markets
                if market.get("volume", 0) >= 10_000
                and not PolymarketClient._has_active_dispute(market)
            ]

    polymarket = FakeMarketClient("polymarket", [
        {
            "market_id": "apple-market",
            "source": "polymarket",
            "question": "Will Apple close above $200?",
            "created_at": "2025-01-01",
            "end_date": "2030-01-01",
            "volume": 20_000,
            "outcome_prices": [0.7, 0.3],
            "metadata": {"outcomes": ["Yes", "No"]},
        },
        {
            "market_id": "unrelated",
            "source": "polymarket",
            "question": "Will oil prices rise?",
            "created_at": "2025-01-01",
            "volume": 20_000,
            "outcome_prices": [0.7, 0.3],
        },
    ])
    kalshi = FakeMarketClient("kalshi", [])
    store = SQLiteStore(str(tmp_path / "sync.db"))
    engine = TickerMarketDiscoveryEngine(
        store, polymarket_client=polymarket, kalshi_client=kalshi
    )

    result = engine.sync_live_markets(("AAPL",))

    assert result["markets_cached"] == 1
    assert result["matches_by_ticker"]["AAPL"] == 1
    assert [market["market_id"] for market in store.get_prediction_markets()] == [
        "apple-market"
    ]
    assert engine.get_ticker_signal("AAPL")["matched_markets"][0]["market_id"] == (
        "apple-market"
    )
    assert store.get_latest_market_sync()["source"] in {"polymarket", "kalshi"}


def test_sp500_scanner_filters_closed_and_expired_cached_markets():
    as_of = "2026-01-01T00:00:00Z"

    class CachedDiscovery:
        def get_ticker_signal(self, ticker, as_of_date=None):
            assert as_of_date == as_of
            markets = []
            if ticker == "AAPL":
                markets = [
                    {
                        "question": "Apple launches a new product?",
                        "contribution": 0.6,
                        "weight": 1.0,
                        "end_date": "2026-02-01",
                    },
                    {
                        "question": "Apple past event",
                        "contribution": -5.0,
                        "weight": 1.0,
                        "end_date": "2025-12-31",
                    },
                    {
                        "question": "Apple closed event",
                        "contribution": -4.0,
                        "weight": 1.0,
                        "closed": True,
                        "end_date": "2026-02-01",
                    },
                    {
                        "question": "Apple disputed event",
                        "contribution": -3.0,
                        "weight": 1.0,
                        "is_disputed": True,
                        "end_date": "2026-02-01",
                    },
                ]
            return {"matched_markets": markets}

    scanner = SP500OpportunityScanner()
    rows = scanner.scan(
        CachedDiscovery(), ("AAPL", "MSFT"), as_of_timestamp=as_of
    )

    assert rows[0]["ticker"] == "AAPL"
    assert rows[0]["found_markets"] == 1
    assert rows[0]["score"] == pytest.approx(0.6)
    assert rows[0]["recommended_setup"] == "Bullish / Call"
    assert len(SP500_LIQUID_CORE) == 25
    assert SP500_LIQUID_TOP15 == SP500_LIQUID_CORE[:15]


class FakeSecClient:
    def __init__(self, facts):
        self.facts = facts

    def fetch_company_facts(self, cik):
        return {"facts": {"us-gaap": self.facts}}

    def fetch_tickers(self):
        raise AssertionError("The test seeds the CIK mapping in SQLite")


def _fact(val, *, fp, form, end, filed, accepted, fy):
    return {
        "val": val,
        "fy": fy,
        "fp": fp,
        "form": form,
        "end": end,
        "filed": filed,
        "accepted": accepted,
        "accn": "accession",
    }


def test_sec_provider_finds_alternative_gaap_tags_and_period_aliases(tmp_path):
    facts = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {
            "units": {
                "USD": [
                    _fact(
                        110_000_000,
                        fp="FY",
                        form="10-K",
                        end="2023-12-31",
                        filed="2025-02-01",
                        accepted="2025-02-01T10:00:00-05:00",
                        fy=2024,
                    ),
                    _fact(
                        125_000_000,
                        fp="ANNUAL",
                        form="10-K",
                        end="2024-12-31",
                        filed="2025-02-01",
                        accepted="2025-02-01T10:00:00-05:00",
                        fy=2024,
                    ),
                    _fact(
                        40_000_000,
                        fp="2Q",
                        form="10-Q",
                        end="2025-06-30",
                        filed="2025-08-01",
                        accepted="2025-08-01T10:00:00Z",
                        fy=2025,
                    ),
                ]
            }
        },
        "EarningsPerShareBasic": {
            "units": {
                "USD / shares": [
                    _fact(
                        3.25,
                        fp="FY",
                        form="10-K",
                        end="2024-12-31",
                        filed="2025-02-01",
                        accepted="2025-02-01T10:00:00-05:00",
                        fy=2024,
                    )
                ]
            }
        },
    }
    store = SQLiteStore(str(tmp_path / "sec-fallback.db"))
    store.save_mapping("TEST", "0000000001", "sec")
    provider = SecProvider(store, FakeSecClient(facts))

    annual = provider.get_value(
        "TEST", "revenue", 2024, "FY", as_of_date="2025-02-01"
    )
    quarterly = provider.get_value(
        "TEST", "revenue", 2025, "Q2", as_of_date="2025-08-01"
    )
    eps = provider.get_value(
        "TEST", "eps_basic", 2024, "FY", as_of_date="2025-02-01"
    )

    assert annual["val"] == 125_000_000
    assert annual["pit_status"] == "safe_pit"
    assert quarterly["val"] == 40_000_000
    assert eps["val"] == 3.25
    assert "RevenueFromContractWithCustomerExcludingAssessedTax" in (
        provider.get_available_concepts("TEST")
    )


def test_sec_provider_does_not_leak_facts_before_acceptance_date(tmp_path):
    facts = {
        "Revenues": {
            "units": {
                "USD": [
                    _fact(
                        99,
                        fp="FY",
                        form="10-K",
                        end="2024-12-31",
                        filed="2025-02-01",
                        accepted="2025-02-01T10:00:00Z",
                        fy=2024,
                    )
                ]
            }
        }
    }
    store = SQLiteStore(str(tmp_path / "sec-pit.db"))
    store.save_mapping("TEST", "0000000001", "sec")
    provider = SecProvider(store, FakeSecClient(facts))

    assert provider.get_value(
        "TEST", "revenue", 2024, as_of_date="2025-01-31"
    ) is None
    assert provider.get_value(
        "TEST", "revenue", 2024, as_of_date="2025-02-01"
    )["val"] == 99


def test_sec_provider_falls_back_to_filing_metadata_when_companyfacts_is_missing(
    tmp_path, caplog
):
    class MissingFactsClient:
        def fetch_company_facts(self, cik):
            raise ConnectionError("404 Not Found")

        def fetch_submissions(self, cik):
            return {"filings": {"recent": {
                "form": ["N-1A", "8-K"],
                "filingDate": ["2025-02-01", "2025-01-01"],
            }}}

    store = SQLiteStore(str(tmp_path / "spy-fallback.db"))
    store.save_mapping("SPY", "0000884394", "sec")
    provider = SecProvider(store, MissingFactsClient())

    assert provider.fetch_and_cache("SPY") == 0
    assert "latest relevant filing: N-1A filed 2025-02-01" in caplog.text


def test_sec_concept_aliases_resolve_common_variants():
    assert get_possible_concepts("total assets")[0] == "Assets"
    assert get_possible_concepts("eps")[0] == "EarningsPerShareBasic"
