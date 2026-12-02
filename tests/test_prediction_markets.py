import pytest

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.clients.kalshi_client import KalshiClient
from pit_layer.clients.polymarket_client import PolymarketClient


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        return self.responses.pop(0)


def _client_options():
    return {"sleep": lambda _: None, "jitter": lambda: 0.0}


def test_prediction_history_is_strictly_point_in_time_and_utc(tmp_path):
    store = SQLiteStore(str(tmp_path / "markets.db"))
    store.save_prediction_markets([{
        "market_id": "m1",
        "source": "polymarket",
        "question": "Will the Fed cut rates?",
        "ticker_mapping": {"ticker": "SPY"},
        "end_date": "2025-01-01",
        "metadata": {"volume": 120},
    }])
    store.save_prediction_history([
        {
            "market_id": "m1", "source": "polymarket",
            "timestamp": "2024-01-01T09:00:00-05:00",
            "probability": 0.4, "volume": 10,
        },
        {
            "market_id": "m1", "source": "polymarket",
            "timestamp": "2024-01-01T15:00:00Z",
            "probability": 0.6, "volume": 20,
        },
    ])

    before_second = store.get_probability_pit(
        "m1", "2024-01-01T14:59:59Z", "polymarket"
    )
    at_second = store.get_probability_pit("m1", "2024-01-01T15:00:00Z", "polymarket")
    market = store.get_prediction_markets("polymarket", "SPY")[0]
    assert before_second["probability"] == pytest.approx(0.4)
    assert at_second["probability"] == pytest.approx(0.6)
    assert market["ticker_mapping"] == {"ticker": "SPY"}
    assert market["metadata"] == {"volume": 120}
    assert store.get_probability_pit("m1", "2023-12-31T23:59:59Z") is None


def test_polymarket_parsing_and_history_request():
    session = FakeSession([
        FakeResponse([{
            "id": "42", "conditionId": "condition-42",
            "question": "Fed cut?", "endDate": "2025-01-01",
            "outcomePrices": '["0.7", "0.3"]',
            "clobTokenIds": '["yes-token", "no-token"]',
        }]),
        FakeResponse({"history": [{"t": 1700000000, "p": 0.72}]}),
    ])
    client = PolymarketClient(session=session, **_client_options())

    market = client.fetch_markets(active=True)[0]
    history = client.fetch_probability_history("yes-token", market_id="condition-42")
    assert market["market_id"] == "condition-42"
    assert market["metadata"]["outcome_prices"] == ["0.7", "0.3"]
    assert market["metadata"]["clob_token_ids"] == ["yes-token", "no-token"]
    assert history[0]["probability"] == pytest.approx(0.72)
    assert session.calls[1][0].endswith("/prices-history")
    assert session.calls[1][1]["market"] == "yes-token"


def test_kalshi_market_and_candlestick_parsing():
    session = FakeSession([
        FakeResponse({"markets": [{
            "ticker": "FED-25", "title": "Fed rate decision", "last_price": 63,
            "close_time": "2025-01-01T00:00:00Z", "volume": 200,
        }]}),
        FakeResponse({"candlesticks": [{
            "end_period_ts": 1700000000, "yes_price": {"close": 68}, "volume": 10,
        }]}),
    ])
    client = KalshiClient(session=session, **_client_options())

    market = client.fetch_markets(series_ticker="FED")[0]
    history = client.fetch_probability_history(
        "FED-25", start_timestamp=1_699_999_999, end_timestamp=1_700_000_001
    )
    assert market["market_id"] == "FED-25"
    assert market["metadata"]["probability"] == pytest.approx(0.63)
    assert history[0]["probability"] == pytest.approx(0.68)
    assert session.calls[0][1]["series_ticker"] == "FED"


def test_kalshi_market_lookup_uses_documented_tickers_filter():
    session = FakeSession([FakeResponse({"markets": [{
        "ticker": "FED-25", "title": "Fed rate decision",
    }]})])
    client = KalshiClient(session=session, **_client_options())

    client.fetch_markets(ticker="FED-25", status=None)

    assert session.calls[0][1]["tickers"] == "FED-25"
    assert "status" not in session.calls[0][1]


def test_public_client_retries_transient_server_errors():
    session = FakeSession([FakeResponse({}, 503), FakeResponse([])])
    client = PolymarketClient(session=session, **_client_options())
    assert client.fetch_events() == []
    assert len(session.calls) == 2


def test_invalid_probability_is_rejected():
    session = FakeSession([FakeResponse({"history": [{"t": 1, "p": 1.2}]})])
    client = PolymarketClient(session=session, **_client_options())
    with pytest.raises(ValueError, match="Wahrscheinlichkeit"):
        client.fetch_probability_history("token")
