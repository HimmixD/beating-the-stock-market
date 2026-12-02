"""Deprecated compatibility wrapper for historical event-to-ticker mapping."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EventMapping:
    ticker: str
    category: str
    confidence: float


class EventMapper:
    """Deprecated; use ``TickerEntityResolver.map_market_question``."""

    _RULES = (
        (("fed", "federal reserve", "interest rate", "fomc"), ("SPY", "macro")),
        (("cpi", "inflation", "consumer price"), ("TLT", "inflation")),
        (("jobs", "employment", "unemployment", "payroll"), ("SPY", "labor")),
        (("nasdaq", "technology", "tech stocks"), ("QQQ", "equities")),
        (("euro", "eur/usd", "ecb"), ("EURUSD=X", "fx")),
        (("nvidia", "nvda"), ("NVDA", "earnings")),
        (("apple", "aapl"), ("AAPL", "earnings")),
        (("tesla", "tsla"), ("TSLA", "earnings")),
    )

    def map_question(self, question: str) -> EventMapping | None:
        normalized = question.casefold()
        for keywords, (ticker, category) in self._RULES:
            if any(keyword in normalized for keyword in keywords):
                return EventMapping(ticker=ticker, category=category, confidence=0.8)
        return None
