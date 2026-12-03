import logging

from pit_layer.clients.sec_client import SecClient
from pit_layer.providers.base import BaseProvider
from pit_layer.utils import get_possible_concepts

logger = logging.getLogger(__name__)

_FISCAL_PERIOD_ALIASES = {
    "FY": ("FY", "ANNUAL", "YEAR", "FISCAL YEAR"),
    "Q1": ("Q1", "1Q", "QTR1", "QTR 1"),
    "Q2": ("Q2", "2Q", "QTR2", "QTR 2"),
    "Q3": ("Q3", "3Q", "QTR3", "QTR 3"),
    "Q4": ("Q4", "4Q", "QTR4", "QTR 4"),
}

class SecProvider(BaseProvider):
    def __init__(self, cache, client: SecClient | None = None):
        super().__init__(cache)
        self.client = client

    def _client(self) -> SecClient:
        if self.client is None:
            self.client = SecClient()
        return self.client

    def _ensure_cik(self, ticker: str) -> str:
        cik = self.cache.get_cik(ticker)
        if cik:
            return cik
            
        client = self._client()
        tickers_data = client.fetch_tickers()
        for entry in tickers_data.values():
            t = entry["ticker"].upper()
            c = str(entry["cik_str"]).zfill(10)
            self.cache.save_mapping(t, c, "sec")
            if t == ticker:
                cik = c
                
        if not cik:
            raise ValueError(f"Ticker {ticker} bei SEC nicht gefunden.")
        return cik

    def fetch_and_cache(self, ticker: str) -> int:
        ticker = ticker.upper().strip()
        cik = self._ensure_cik(ticker)
        try:
            facts_data = self._client().fetch_company_facts(cik)
        except ConnectionError as error:
            self._log_facts_fallback(ticker, cik, str(error))
            return 0
        facts = facts_data.get("facts", {}).get("us-gaap", {})
        if not facts:
            self._log_facts_fallback(
                ticker, cik, "SEC companyfacts enthält keine US-GAAP-Fakten"
            )
            return 0
        records = []
        for concept, details in facts.items():
            for items in details.get("units", {}).values():
                for item in items:
                    form = item.get("form")
                    if form not in {"10-K", "10-Q", "10-K/A", "10-Q/A"}:
                        continue
                    end_date = item.get("end")
                    try:
                        fiscal_year = int(item.get("fy") or str(end_date)[:4])
                    except (TypeError, ValueError):
                        continue
                    fiscal_period = self._normalize_period(
                        item.get("fp"), form, end_date
                    )
                    filed = item.get("filed")
                    if not fiscal_period or not filed:
                        continue
                    raw_accepted = item.get("accepted") or f"{filed}T23:59:59"
                    try:
                        accepted = self.cache._normalize_timestamp(raw_accepted)
                    except (TypeError, ValueError):
                        logger.warning("Skipping SEC fact with invalid accepted date")
                        continue
                    records.append((
                        ticker, concept, item.get("val"), fiscal_year, fiscal_period,
                        item.get("start"), end_date, filed, accepted, form,
                        item.get("accn"), "sec",
                    ))
        if records:
            self.cache.save_facts(records)
        return len(records)

    def _log_facts_fallback(self, ticker: str, cik: str, reason: str) -> None:
        try:
            recent = self._client().fetch_submissions(cik).get(
                "filings", {}
            ).get("recent", {})
        except ConnectionError as error:
            logger.warning(
                "SEC companyfacts unavailable for %s (CIK %s): %s; "
                "submissions fallback also failed: %s",
                ticker, cik, reason, error,
            )
            return
        forms = recent.get("form", [])
        filed = recent.get("filingDate", [])
        latest = next(
            (
                f"{forms[index]} filed {filed[index]}"
                for index in range(min(len(forms), len(filed)))
                if forms[index] in {"10-K", "10-Q", "S-1", "N-1A", "485BPOS"}
            ),
            "no recent prospectus or periodic filing found",
        )
        logger.warning(
            "SEC companyfacts unavailable for %s (CIK %s): %s. "
            "Using submissions metadata only; latest relevant filing: %s.",
            ticker, cik, reason, latest,
        )

    @staticmethod
    def _normalize_period(
        period: str | None, form: str, end_date: str | None
    ) -> str | None:
        normalized = (period or "").strip().upper()
        for canonical, aliases in _FISCAL_PERIOD_ALIASES.items():
            if normalized in aliases:
                return canonical
        if form in {"10-K", "10-K/A"}:
            return "FY"
        if form in {"10-Q", "10-Q/A"} and end_date:
            try:
                month = int(end_date[5:7])
            except (TypeError, ValueError):
                return None
            return f"Q{((month - 1) // 3) + 1}"
        return None

    @staticmethod
    def _query_periods(period: str) -> tuple[str, ...]:
        normalized = period.strip().upper()
        for canonical, aliases in _FISCAL_PERIOD_ALIASES.items():
            if normalized == canonical or normalized in aliases:
                return aliases
        return (normalized,)

    def _query_as_of_date(self, as_of_date: str | None) -> str | None:
        if not as_of_date:
            return None
        timestamp = (
            f"{as_of_date}T23:59:59.999999Z"
            if len(as_of_date) == 10 else as_of_date
        )
        return self.cache._normalize_timestamp(timestamp)

    def _find_value(
        self,
        ticker: str,
        concepts: list[str],
        year: int,
        periods: tuple[str, ...],
        as_of_date: str | None,
    ) -> dict | None:
        for sec_concept in concepts:
            for fiscal_period in periods:
                result = self.cache.get_pit_value(
                    ticker, sec_concept, year, fiscal_period, as_of_date
                )
                if result is not None and result.get("val") is not None:
                    return result
        return None

    def get_value(
        self,
        ticker: str,
        concept: str,
        year: int,
        period: str = "FY",
        as_of_date: str | None = None,
    ) -> dict | None:
        ticker = ticker.upper().strip()
        normalized_concept = concept.strip().lower().replace(" ", "_").replace("-", "_")
        query_as_of = self._query_as_of_date(as_of_date)
        concepts = get_possible_concepts(normalized_concept)
        periods = self._query_periods(period)
        result = self._find_value(ticker, concepts, year, periods, query_as_of)
        if result is None:
            logger.info("Loading SEC facts for %s", ticker)
            self.fetch_and_cache(ticker)
            result = self._find_value(ticker, concepts, year, periods, query_as_of)
        if result is not None:
            return self._enrich_result(result, as_of_date)

        if normalized_concept == "free_cash_flow":
            operating_cash_flow = self._find_value(
                ticker,
                get_possible_concepts("operating_cash_flow"),
                year,
                periods,
                query_as_of,
            )
            capex = self._find_value(
                ticker, get_possible_concepts("capex"), year, periods, query_as_of
            )
            if (
                operating_cash_flow is not None
                and capex is not None
                and operating_cash_flow.get("val") is not None
                and capex.get("val") is not None
            ):
                derived = dict(operating_cash_flow)
                derived["val"] = float(operating_cash_flow["val"]) - abs(float(capex["val"]))
                derived["filed"] = max(
                    operating_cash_flow.get("filed") or "",
                    capex.get("filed") or "",
                )
                derived["accepted"] = max(
                    operating_cash_flow.get("accepted") or "",
                    capex.get("accepted") or "",
                )
                derived["derived"] = True
                return self._enrich_result(derived, as_of_date)
        return None

    def get_available_concepts(self, ticker: str) -> list[str]:
        """Return SEC concepts already cached for a ticker without network access."""
        return self.cache.get_available_concepts(ticker)

    def _enrich_result(self, result: dict, as_of_date: str | None) -> dict:
        """Fügt den Vertrauens-Tag (PIT Confidence) hinzu."""
        result["pit_status"] = "safe_pit" if as_of_date else "latest_snapshot_warning_lookahead"
        return result