from typing import Optional
from pit_layer.cache.sqlite_store import SQLiteStore
from pit_layer.providers.sec_provider import SecProvider
from pit_layer.providers.global_provider import GlobalProvider
from pit_layer.providers.actions_provider import ActionsProvider
from pit_layer.providers.insider_provider import InsiderProvider

class PitRouter:
    def __init__(self, cache: Optional[SQLiteStore] = None,
                 sec_provider: Optional[SecProvider] = None,
                 global_provider: Optional[GlobalProvider] = None,
                 actions_provider: Optional[ActionsProvider] = None,
                 insider_provider: Optional[InsiderProvider] = None):
        self.cache = cache or SQLiteStore()
        self.sec_provider = sec_provider or SecProvider(self.cache)
        self.global_provider = global_provider or GlobalProvider(self.cache)
        self.actions_provider = actions_provider or ActionsProvider(self.cache)
        self.insider_provider = insider_provider or InsiderProvider(self.cache)

    def _is_us_ticker(self, ticker: str) -> bool:
        # Enhanced routing: check known international exchange suffixes first
        ticker = ticker.upper().strip()
        international_suffixes = [".VI", ".DE", ".TO", ".L", ".PA", ".SA", ".MC", ".IS", ".SW"]
        if any(ticker.endswith(s) for s in international_suffixes):
            return False
        # Check for dot in ticker (traditional heuristic)
        if "." in ticker:
            return False
        # Default to US ticker
        return True

    def get_value(self, ticker: str, concept: str, year: int, period: str = "FY", as_of_date: Optional[str] = None) -> Optional[dict]:
        if self._is_us_ticker(ticker):
            return self.sec_provider.get_value(ticker, concept, year, period, as_of_date)
        else:
            return self.global_provider.get_value(ticker, concept, year, period, as_of_date)

    def get_splits(self, ticker: str, as_of_date: Optional[str] = None) -> list:
        """Gibt eine Liste aller historischen Splits eines Tickers zurück."""
        return self.actions_provider.get_splits(ticker, as_of_date)

    def get_insider_trades(
        self, ticker: str, as_of_date: Optional[str] = None,
        start_date: Optional[str] = None, end_date: Optional[str] = None,
        refresh: bool = True,
    ) -> list:
        if not self._is_us_ticker(ticker):
            raise ValueError("SEC-Insiderdaten sind nur für US-Ticker verfügbar.")
        return self.insider_provider.get_insider_trades(
            ticker, as_of_date, start_date, end_date, refresh
        )

    def get_insider_signal(self, ticker: str, as_of_date: Optional[str] = None) -> dict:
        trades = self.get_insider_trades(ticker, as_of_date)
        return self.insider_provider.score_trade_signal(trades)

    def get_ownership_filings(
        self,
        ticker: str,
        as_of_date: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> list[dict]:
        if not self._is_us_ticker(ticker):
            raise ValueError("SEC-Ownership-Daten sind nur für US-Ticker verfügbar.")
        return self.insider_provider.get_ownership_filings(
            ticker, as_of_date, start_date, end_date
        )