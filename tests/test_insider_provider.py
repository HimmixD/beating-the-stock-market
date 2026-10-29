import pandas as pd

from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.providers.insider_provider import InsiderProvider
from strategy_layer.strategies.templates import InsiderTradeStrategy


FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Mark Example</rptOwnerName><rptOwnerCik>123</rptOwnerCik></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>1</isOfficer><isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable><nonDerivativeTransaction>
    <transactionDate><value>2024-01-03</value></transactionDate>
    <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
    <transactionAmounts><transactionShares><value>1000</value></transactionShares>
      <transactionPricePerShare><value>20</value></transactionPricePerShare></transactionAmounts>
    <postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
  </nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""


def test_form4_parser_normalizes_purchase():
    rows = InsiderProvider._parse_form4(FORM4, "AAPL", "4", "2024-01-05", "0001-24-000001")
    assert rows[0]["person_name"] == "Mark Example"
    assert rows[0]["role"] == "officer"
    assert rows[0]["value"] == 20_000


def test_form4_parser_falls_back_for_malformed_markup():
    malformed = FORM4.replace(
        "</reportingOwner>", "</reportingOwner-broken>"
    )
    rows = InsiderProvider._parse_form4(
        malformed, "AAPL", "4", "2024-01-05", "0001-24-000001"
    )
    assert rows[0]["transaction_code"] == "P"
    assert rows[0]["value"] == 20_000


def test_trades_are_point_in_time_filtered_and_signal_is_explainable(tmp_path):
    store = SQLiteStore(str(tmp_path / "insiders.db"))
    store.save_insider_trades([(
        "AAPL", "Mark Example", "123", "officer", None, None, 1.0,
        "2024-01-03", "2024-01-05", "2024-01-05", 1000, 20, 20_000,
        5000, "P", "4", "0001", "sec_edgar",
    )])
    provider = InsiderProvider(store)
    assert provider.get_trades("AAPL", as_of_date="2024-01-04", refresh=False) == []
    rows = provider.get_trades("AAPL", as_of_date="2024-01-05", refresh=False)
    signal = provider.score_trade_signal(rows)
    assert signal["signal"] == "buy"
    assert signal["buy_value"] == 20_000
    assert provider.get_trades("AAPL", as_of_date="2024-01-05", refresh=False) == rows


def test_daily_score_and_strategy():
    index = pd.date_range("2024-01-01", periods=3, freq="D")
    score = InsiderProvider.build_daily_score([{
        "available_date": "2024-01-02", "transaction_code": "P",
        "value": 100, "influence_score": 1.0,
    }], index)
    assert score.tolist() == [0.0, 100.0, 100.0]
    assert InsiderTradeStrategy(50).generate_signals(
        pd.DataFrame({"insider_score": score}, index=index)
    ).tolist() == [0.0, 1.0, 1.0]
