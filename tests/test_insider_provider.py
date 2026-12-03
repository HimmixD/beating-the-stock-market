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


def test_form3_parser_includes_reported_beneficial_holdings():
    form3 = """<ownershipDocument>
      <periodOfReport>2024-01-03</periodOfReport>
      <reportingOwner><reportingOwnerId><rptOwnerName>Mark Example</rptOwnerName>
        <rptOwnerCik>123</rptOwnerCik></reportingOwnerId></reportingOwner>
      <nonDerivativeTable><nonDerivativeHolding>
        <sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction>
      </nonDerivativeHolding></nonDerivativeTable>
    </ownershipDocument>"""

    rows = InsiderProvider._parse_form4(
        form3, "AAPL", "3", "2024-01-05", "0001-24-000001"
    )

    assert rows[0]["transaction_date"] == "2024-01-03"
    assert rows[0]["shares_after"] == 5000


def test_ownership_briefing_formats_insider_and_13d_rows():
    briefing = InsiderProvider.format_ownership_briefing([
        {
            "form": "4", "transaction_date": "2024-01-03",
            "person_name": "Mark Example", "transaction_code": "P",
            "shares": 1000, "value": 20_000, "shares_after": 5000,
        },
        {
            "form": "SC 13D", "filed": "2024-01-05",
            "person_name": "Example Capital", "shares": 1_000_000,
            "ownership_percent": 5.2,
        },
    ])

    assert "Mark Example | Form 4 | Kauf, 1,000 Stück, $20,000" in briefing
    assert "Example Capital | Form SC 13D | 1,000,000 Stück, 5.2% Anteil" in briefing
    assert "<table" not in briefing


def test_beneficial_ownership_filings_are_loaded_from_sec_submissions(tmp_path):
    class OwnershipClient:
        def fetch_submissions(self, cik):
            return {"filings": {"recent": {
                "form": ["SC 13D"],
                "accessionNumber": ["0001-24-000001"],
                "filingDate": ["2024-01-05"],
                "primaryDocument": ["ownership.html"],
            }}}

        def fetch_filing(self, cik, accession, document):
            return (
                "<p>Name of Reporting Person: Example Capital LP</p>"
                "<p>Aggregate amount of shares beneficially owned: 1,000,000</p>"
                "<p>Percent of class represented by amount in row: 5.2%</p>"
            )

    store = SQLiteStore(str(tmp_path / "ownership.db"))
    store.save_mapping("AAPL", "0000320193", "sec")
    filings = InsiderProvider(store, OwnershipClient()).get_ownership_filings("AAPL")

    assert len(filings) == 1
    assert filings[0]["form"] == "SC 13D"
    assert filings[0]["person_name"] == "Example Capital LP"
    assert filings[0]["shares"] == 1_000_000
    assert filings[0]["ownership_percent"] == 5.2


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
