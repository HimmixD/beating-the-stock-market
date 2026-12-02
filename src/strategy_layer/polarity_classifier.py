"""Offline-first classification of a market's YES outcome impact on a ticker."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import requests

_BEARISH_PATTERNS = (
    r"\bbelow\b", r"\bunder\b", r"\bless\s+than\b", r"\blower\s+than\b",
    r"\bdrops?\b", r"\bfalls?\b", r"\bcrashes?\b", r"\bmiss(?:es|ed)?\b",
    r"\bloses?\b", r"\blawsuit\b", r"\bsu(?:es|ed|ing)\b", r"\bantitrust\b",
    r"\bfines?\b", r"\bbans?\b", r"\bstrikes?\b", r"\btariffs?\b",
    r"\bdelays?\b", r"\brecalls?\b", r"\binvestigat\w*\b",
)
_BULLISH_PATTERNS = (
    r"\babove\b", r"\bover\b", r"\bexceeds?\b", r"\bhigher\s+than\b",
    r"\bbeats?\b", r"\bwins?\b", r"\bsurges?\b", r"\brecord\b",
    r"\bapproves?\b", r"\blaunch(?:es|ed)?\b", r"\bacquires?\b",
    r"\boutperform\w*\b",
)
_RESOLVES_RISK = re.compile(
    r"\b(?:avoid|avoids|avoided|avert|averts|averted|prevent|prevents|prevented)"
    r"\b.{0,30}\b(?:strike|lawsuit|fine|ban|tariff|delay|recall|investigation)\b",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)


class MarketPolarityClassifier:
    def __init__(
        self,
        *,
        ollama_url: str = "http://localhost:11434/api/generate",
        ollama_model: str = "llama3.2:1b",
        timeout: float = 2.0,
        session: Any | None = None,
        enable_ollama_fallback: bool = True,
    ) -> None:
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.timeout = min(max(timeout, 0.1), 2.0)
        self.session = session or requests
        self.enable_ollama_fallback = enable_ollama_fallback

    def classify(self, question: str, relation: str = "direct") -> dict:
        if not question.strip():
            return {"polarity": 0.0, "confidence": 0.0}
        if _RESOLVES_RISK.search(question):
            polarity, confidence = 1.0, 0.9
        else:
            bearish = self._first_match(_BEARISH_PATTERNS, question)
            bullish = self._first_match(_BULLISH_PATTERNS, question)
            if bearish is None and bullish is None:
                polarity, confidence = (
                    self._ollama_fallback(question)
                    if self.enable_ollama_fallback else (0.0, 0.0)
                )
            elif bearish is not None and (
                bullish is None or bearish.start() <= bullish.start()
            ):
                polarity, confidence = -1.0, 0.9
            else:
                polarity, confidence = 1.0, 0.9
            if re.search(r"\b(?:not|never)\s+(?:\w+\s+){0,2}(?:below|under|drop|fall)\b",
                         question, re.IGNORECASE):
                polarity = 1.0
        if relation == "competitor":
            polarity *= -1.0
        return {"polarity": polarity, "confidence": confidence}

    @staticmethod
    def _first_match(patterns: tuple[str, ...], question: str) -> re.Match | None:
        matches = [
            match for pattern in patterns
            if (match := re.search(pattern, question, re.IGNORECASE))
        ]
        return min(matches, key=lambda match: match.start()) if matches else None

    def _ollama_fallback(self, question: str) -> tuple[float, float]:
        try:
            response = self.session.post(
                self.ollama_url,
                json={
                    "model": self.ollama_model,
                    "stream": False,
                    "format": "json",
                    "prompt": (
                        "Return JSON only with polarity (-1, 0, or 1) and confidence "
                        "(0 to 1). Determine whether a YES outcome is positive or "
                        f"negative for a public company's stock. Question: {question}"
                    ),
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            parsed = json.loads(payload["response"]) if isinstance(
                payload.get("response"), str
            ) else payload
            polarity = float(parsed["polarity"])
            confidence = float(parsed["confidence"])
            if polarity not in {-1.0, 0.0, 1.0} or not 0 <= confidence <= 1:
                logger.warning("Ollama returned invalid polarity classification")
                return 0.0, 0.0
            return polarity, confidence
        except (
            requests.RequestException, ValueError, KeyError, TypeError, json.JSONDecodeError
        ) as exc:
            logger.warning("Ollama polarity fallback unavailable: %s", exc)
            return 0.0, 0.0
