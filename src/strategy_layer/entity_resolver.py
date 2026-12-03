"""Resolve ticker identities and related market-search entities."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

import requests
from yfinance.exceptions import YFException

from strategy_layer.sp500_universe import (
    SP500_ALIASES,
    is_sp500_ticker,
    normalize_sp500_ticker,
)

logger = logging.getLogger(__name__)

_RELATION_WEIGHTS = {
    "direct": 1.0,
    "subsidiary": 1.0,
    "competitor": 0.4,
    "supply_chain": 0.5,
}

_KNOWN_ENTITIES: dict[str, dict[str, list[str]]] = {
    "SPY": {
        "direct": [
            "Fed", "Federal Reserve", "interest rate", "FOMC", "jobs",
            "employment", "unemployment", "payroll",
        ],
    },
    "TLT": {
        "direct": ["CPI", "inflation", "consumer price"],
    },
    "QQQ": {
        "direct": ["Nasdaq", "technology", "tech stocks"],
    },
    "EURUSD=X": {
        "direct": ["euro", "EUR/USD", "ECB"],
    },
    "AMZN": {
        "direct": ["Amazon", "Amazon.com", "AWS", "Amazon Web Services", "Prime", "Andy Jassy"],
        "competitor": ["Walmart", "WMT", "Microsoft Azure", "Google Cloud", "Temu", "Shein"],
        "supply_chain": [
            "UPS", "United Parcel Service", "FedEx", "FDX", "US Tariffs",
            "China Tariffs", "Retail Sales", "Consumer Spending",
        ],
    },
    "MSFT": {
        "direct": ["Microsoft", "Azure", "OpenAI", "Copilot", "Satya Nadella"],
        "competitor": ["Amazon AWS", "Amazon Web Services", "Google Cloud", "GOOGL"],
        "supply_chain": ["AI chips", "NVIDIA", "NVDA", "data center"],
    },
    "GOOGL": {
        "direct": ["Google", "Alphabet", "YouTube", "Waymo", "DeepMind"],
        "competitor": ["Microsoft Azure", "Bing", "OpenAI"],
        "supply_chain": ["NVIDIA", "NVDA", "AI chips", "digital advertising"],
    },
    "AAPL": {
        "direct": [
            "Apple", "AAPL", "iPhone", "Tim Cook", "iOS", "App Store",
            "Apple TV", "Apple Watch", "Mac", "Vision Pro",
        ],
        "competitor": ["Samsung", "Android", "Huawei"],
        "supply_chain": ["Foxconn", "TSMC", "Taiwan"],
    },
    "TSLA": {
        "direct": ["Tesla", "Elon Musk", "Cybertruck", "Full Self Driving", "FSD"],
        "competitor": ["BYD", "Rivian", "Lucid Motors"],
        "supply_chain": ["lithium", "Panasonic", "EV tax credit"],
    },
    "NVDA": {
        "direct": ["NVIDIA", "Jensen Huang", "CUDA", "GeForce"],
        "competitor": ["AMD", "Advanced Micro Devices", "Intel", "INTC", "Broadcom"],
        "supply_chain": ["TSMC", "Taiwan", "AI data center"],
    },
}


@dataclass(frozen=True)
class SearchEntity:
    term: str
    relation: str
    base_weight: float
    polarity_multiplier: float


class TickerEntityResolver:
    def __init__(
        self,
        metadata_fetcher: Callable[[str], dict] | None = None,
        *,
        known_only: bool = False,
    ) -> None:
        self.metadata_fetcher = metadata_fetcher or self._fetch_yfinance_metadata
        self.known_only = known_only
        self._resolved: dict[str, list[SearchEntity]] = {}

    def resolve(self, ticker: str) -> list[SearchEntity]:
        symbol = normalize_sp500_ticker(ticker)
        if not symbol:
            raise ValueError("Ticker darf nicht leer sein.")
        if symbol in self._resolved:
            return list(self._resolved[symbol])
        entities = [
            SearchEntity(symbol, "direct", _RELATION_WEIGHTS["direct"], 1.0)
        ]
        metadata = {} if self.known_only else self._metadata(symbol)
        name = self._clean_company_name(
            metadata.get("shortName") or metadata.get("longName") or ""
        )
        if name and name.casefold() != symbol.casefold():
            entities.append(SearchEntity(name, "direct", 1.0, 1.0))
        if is_sp500_ticker(symbol):
            entities.extend(
                SearchEntity(alias, "direct", _RELATION_WEIGHTS["direct"], 1.0)
                for alias in SP500_ALIASES[symbol]
            )
        for relation, terms in _KNOWN_ENTITIES.get(symbol, {}).items():
            for term in terms:
                entities.append(SearchEntity(
                    term,
                    relation,
                    _RELATION_WEIGHTS[relation],
                    -1.0 if relation == "competitor" else 1.0,
                ))
        seen: set[str] = set()
        deduplicated = []
        for entity in entities:
            key = entity.term.casefold()
            if key not in seen:
                seen.add(key)
                deduplicated.append(entity)
        self._resolved[symbol] = deduplicated
        return list(deduplicated)

    def match_market(self, ticker: str, question: str) -> SearchEntity | None:
        normalized = question.casefold()
        matches = [
            entity for entity in self.resolve(ticker)
            if self._term_matches(entity.term, normalized)
        ]
        if not matches:
            return None
        priority = {"direct": 0, "subsidiary": 1, "competitor": 2, "supply_chain": 3}
        return min(matches, key=lambda entity: (priority[entity.relation], -len(entity.term)))

    def map_market_question(self, question: str) -> str | None:
        """Map known macro/company questions to a ticker through the resolver."""
        for ticker in ("SPY", "TLT", "QQQ", "EURUSD=X", "NVDA", "AAPL", "TSLA"):
            if self.match_market(ticker, question) is not None:
                return ticker
        return None

    @staticmethod
    def _term_matches(term: str, text: str) -> bool:
        escaped = re.escape(term.casefold()).replace(r"\ ", r"\s+")
        return re.search(rf"(?<!\w){escaped}(?!\w)", text) is not None

    def _metadata(self, ticker: str) -> dict:
        try:
            data = self.metadata_fetcher(ticker)
            return data if isinstance(data, dict) else {}
        except (YFException, requests.RequestException, ValueError, TypeError, KeyError) as exc:
            logger.warning("yfinance entity metadata unavailable for %s: %s", ticker, exc)
            return {}

    @staticmethod
    def _fetch_yfinance_metadata(ticker: str) -> dict:
        import yfinance as yf

        return yf.Ticker(ticker).info

    @staticmethod
    def _clean_company_name(name: str) -> str:
        cleaned = re.sub(
            r"\b(incorporated|inc|corporation|corp|company|co|limited|ltd|plc)\b",
            "",
            name,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"[.,]", " ", cleaned)
        return " ".join(cleaned.split()).strip()
