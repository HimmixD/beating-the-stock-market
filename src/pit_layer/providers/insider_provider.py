"""SEC insider and ownership data with point-in-time safe normalization."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Optional
import pandas as pd

from pit_layer.clients.sec_client import SecClient


_FORM4_FORMS = {"3", "4", "5", "3/A", "4/A", "5/A"}
_OWNERSHIP_FORMS = {"SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A", "13F-HR", "13F-HR/A"}


def _text(node: Optional[ET.Element], path: str) -> Optional[str]:
    if node is None:
        return None
    value = node.findtext(path)
    return value.strip() if value else None


def _number(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        return float(re.sub(r"[,$]", "", value))
    except ValueError:
        return None


def _tag_value(text: str, tag: str) -> Optional[str]:
    match = re.search(
        rf"<(?:[\w.-]+:)?{re.escape(tag)}\b[^>]*>\s*([^<]+?)\s*</",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return match.group(1).strip() if match else None


def _tag_block_value(text: str, container: str, tag: str) -> Optional[str]:
    match = re.search(
        rf"<(?:[\w.-]+:)?{re.escape(container)}\b[^>]*>(.*?)</"
        rf"(?:[\w.-]+:)?{re.escape(container)}\s*>",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return _tag_value(match.group(1), tag) if match else None


class InsiderProvider:
    """Fetches Form 3/4/5 transactions and ownership filings from EDGAR."""

    def __init__(self, cache, client: SecClient | None = None):
        self.cache = cache
        self.client = client

    def _client(self) -> SecClient:
        if self.client is None:
            self.client = SecClient()
        return self.client

    def _ensure_cik(self, ticker: str) -> str:
        from pit_layer.providers.sec_provider import SecProvider
        return SecProvider(self.cache, self._client())._ensure_cik(ticker)

    @staticmethod
    def _default_influence(role: Optional[str]) -> float:
        role = role or ""
        if "ten_percent_owner" in role:
            return 0.8
        if "officer" in role:
            return 0.7
        if "director" in role:
            return 0.6
        return 0.0

    @staticmethod
    def _parse_form4(xml: str, ticker: str, form: str, filed: str, accession: str) -> list:
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return InsiderProvider._parse_form4_tolerant(xml, ticker, form, filed, accession)
        return InsiderProvider._parse_form4_tree(root, ticker, form, filed, accession)

    @staticmethod
    def _parse_form4_tree(root: ET.Element, ticker: str, form: str, filed: str,
                          accession: str) -> list:
        owner = root.find(".//reportingOwner")
        name = _text(owner, "reportingOwnerId/rptOwnerName") or "Unknown"
        person_cik = _text(owner, "reportingOwnerId/rptOwnerCik")
        relationship = owner.find("reportingOwnerRelationship") if owner is not None else None
        roles = [
            label for label, path in (
                ("director", "isDirector"), ("officer", "isOfficer"),
                ("ten_percent_owner", "isTenPercentOwner"),
            ) if _text(relationship, path) == "1"
        ]
        role = ", ".join(roles) or None
        records = []
        for transaction in root.findall(".//nonDerivativeTransaction"):
            transaction_date = _text(transaction, "transactionDate/value")
            code = _text(transaction, "transactionCoding/transactionCode")
            shares = _number(_text(transaction, "transactionAmounts/transactionShares/value"))
            price = _number(_text(transaction, "transactionAmounts/transactionPricePerShare/value"))
            shares_after = _number(_text(
                transaction, "postTransactionAmounts/sharesOwnedFollowingTransaction/value"
            ))
            records.append({
                "ticker": ticker, "person_name": name, "person_cik": person_cik,
                "role": role, "transaction_date": transaction_date, "filed": filed,
                "available_date": filed, "shares": shares, "price": price,
                "value": shares * price if shares is not None and price is not None else None,
                "shares_after": shares_after, "transaction_code": code, "form": form,
                "accession": accession, "source": "sec_edgar",
                "influence_score": InsiderProvider._default_influence(role),
            })
        return records

    @staticmethod
    def _parse_form4_tolerant(text: str, ticker: str, form: str, filed: str,
                              accession: str) -> list:
        """Fallback for SEC legacy filings with malformed XML markup."""
        owner_block = re.search(
            r"<(?:[\w.-]+:)?reportingOwner\b[^>]*>(.*?)</"
            r"(?:[\w.-]+:)?reportingOwner\s*>",
            text, flags=re.IGNORECASE | re.DOTALL,
        )
        owner_text = owner_block.group(1) if owner_block else text
        name = _tag_block_value(owner_text, "reportingOwnerId", "rptOwnerName") or "Unknown"
        person_cik = _tag_block_value(owner_text, "reportingOwnerId", "rptOwnerCik")
        role_values = [
            label for label, tag in (
                ("director", "isDirector"), ("officer", "isOfficer"),
                ("ten_percent_owner", "isTenPercentOwner"),
            ) if _tag_value(owner_text, tag) == "1"
        ]
        role = ", ".join(role_values) or None
        transactions = re.findall(
            r"<(?:[\w.-]+:)?nonDerivativeTransaction\b[^>]*>(.*?)(?="
            r"<(?:[\w.-]+:)?nonDerivativeTransaction\b|</"
            r"(?:[\w.-]+:)?nonDerivativeTable\b|$)",
            text, flags=re.IGNORECASE | re.DOTALL,
        )
        records = []
        for transaction in transactions:
            shares = _number(_tag_block_value(transaction, "transactionShares", "value"))
            price = _number(_tag_block_value(transaction, "transactionPricePerShare", "value"))
            records.append({
                "ticker": ticker, "person_name": name, "person_cik": person_cik,
                "role": role, "transaction_date": _tag_block_value(
                    transaction, "transactionDate", "value"
                ), "filed": filed, "available_date": filed,
                "shares": shares, "price": price,
                "value": shares * price if shares is not None and price is not None else None,
                "shares_after": _tag_block_value(
                    transaction, "sharesOwnedFollowingTransaction", "value"
                ),
                "transaction_code": _tag_block_value(
                    transaction, "transactionCoding", "transactionCode"
                ),
                "form": form, "accession": accession, "source": "sec_edgar",
                "influence_score": InsiderProvider._default_influence(role),
            })
        return records

    def fetch_and_cache(self, ticker: str, forms: set[str] | None = None) -> int:
        ticker = ticker.upper().strip()
        forms = forms or (_FORM4_FORMS | _OWNERSHIP_FORMS)
        cik = self._ensure_cik(ticker)
        submissions = self._client().fetch_submissions(cik)
        recent = submissions.get("filings", {}).get("recent", {})
        records = []
        documents = recent.get("primaryDocument", [])
        for index, form in enumerate(recent.get("form", [])):
            if form not in forms:
                continue
            accession = recent["accessionNumber"][index]
            filed = recent["filingDate"][index]
            document = documents[index] if index < len(documents) else None
            if not document or form not in _FORM4_FORMS:
                continue
            xml = self._client().fetch_filing(cik, accession, document)
            try:
                records.extend(self._parse_form4(xml, ticker, form, filed, accession))
            except (ET.ParseError, ValueError) as error:
                print(f"SEC Form {form} {accession} konnte nicht gelesen werden: {error}")
        tuples = [
            (r["ticker"], r["person_name"], r["person_cik"], r["role"], None, None,
             r["influence_score"],
             r["transaction_date"], r["filed"], r["available_date"], r["shares"], r["price"],
             r["value"], r["shares_after"], r["transaction_code"], r["form"],
             r["accession"], r["source"])
            for r in records if r["transaction_date"]
        ]
        if tuples:
            self.cache.save_insider_trades(tuples)
        return len(tuples)

    def get_insider_trades(
        self, ticker: str, as_of_date: Optional[str] = None,
        start_date: Optional[str] = None, end_date: Optional[str] = None,
        refresh: bool = True,
    ) -> list:
        ticker = ticker.upper().strip()
        if refresh:
            self.fetch_and_cache(ticker)
        return self.cache.get_insider_trades(ticker, as_of_date, start_date, end_date)

    def get_trades(
        self, ticker: str, as_of_date: Optional[str] = None,
        start_date: Optional[str] = None, end_date: Optional[str] = None,
        refresh: bool = True,
    ) -> list:
        """Backward-compatible alias for get_insider_trades."""
        return self.get_insider_trades(
            ticker, as_of_date, start_date, end_date, refresh
        )

    def set_person_profile(
        self, person_name: str, origin: Optional[str] = None,
        influence_category: Optional[str] = None, influence_score: float = 0.0,
    ) -> None:
        """Adds human-reviewed attribution; SEC does not publish political/influencer status."""
        self.cache.update_person_profile(
            person_name, origin, influence_category, float(influence_score)
        )

    @staticmethod
    def score_trade_signal(trades: list, min_influence: float = 0.7) -> dict:
        """Aggregates buy-coded Form 4 rows into an explainable signal."""
        buys = [
            row for row in trades
            if row.get("transaction_code") in {"P", "A"}
            and (row.get("value") or 0) > 0
            and (row.get("influence_score") or 0) >= min_influence
        ]
        total = sum(row["value"] for row in buys)
        people = sorted({row["person_name"] for row in buys})
        return {
            "signal": "buy" if buys else "neutral",
            "buy_value": total,
            "people": people,
            "trade_count": len(buys),
            "reason": (
                f"{len(people)} einflussreiche Person(en) kauften "
                f"{total:,.0f} USD in SEC Form-4-Transaktionen."
                if buys else "Keine qualifizierende einflussreiche Kauftransaktion."
            ),
        }

    @staticmethod
    def build_daily_score(trades: list, index: pd.DatetimeIndex) -> pd.Series:
        """Creates a daily score using only rows available by each trading day."""
        score = pd.Series(0.0, index=index)
        for row in trades:
            available = pd.to_datetime(row["available_date"]).normalize()
            value = float(row.get("value") or 0.0)
            influence = float(row.get("influence_score") or 0.0)
            if row.get("transaction_code") in {"P", "A"} and value > 0:
                score.loc[score.index >= available] += value * max(influence, 0.0)
        return score
