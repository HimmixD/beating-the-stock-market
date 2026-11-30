"""Broker abstraction and manual Trade Republic order assistant."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class OrderInstruction:
    underlying: str
    direction: Literal["long", "short"]
    product_type: Literal["warrant", "knock_out"]
    target_leverage: float
    strike_or_barrier: float
    position_size_eur: float
    stop_loss: float | None = None
    take_profit: float | None = None
    execution_mode: str = "manual"


class BaseBroker(ABC):
    @abstractmethod
    def create_order(self, instruction: OrderInstruction) -> dict:
        """Translate an order instruction into a broker-specific payload."""


class TradeRepublicManualBridge(BaseBroker):
    def create_order(self, instruction: OrderInstruction) -> dict:
        if not instruction.underlying.strip():
            raise ValueError("Underlying darf nicht leer sein.")
        if instruction.direction not in ("long", "short"):
            raise ValueError("Richtung muss long oder short sein.")
        if instruction.product_type not in ("warrant", "knock_out"):
            raise ValueError("Unbekannter Produkttyp.")
        if not all(map(math.isfinite, (
            instruction.target_leverage,
            instruction.strike_or_barrier,
            instruction.position_size_eur,
        ))):
            raise ValueError("Orderparameter müssen endlich sein.")
        if (
            instruction.target_leverage <= 0
            or instruction.strike_or_barrier <= 0
            or instruction.position_size_eur < 0
        ):
            raise ValueError("Hebel, Strike/Barriere oder Positionsgröße ungültig.")
        if instruction.execution_mode != "manual":
            raise ValueError("Diese Bridge unterstützt ausschließlich manuelle Ausführung.")
        return {
            "broker": "Trade Republic",
            "execution_mode": "manual",
            "underlying": instruction.underlying.strip().upper(),
            "direction": instruction.direction,
            "product_type": instruction.product_type,
            "target_leverage": instruction.target_leverage,
            "strike_or_barrier": instruction.strike_or_barrier,
            "position_size_eur": instruction.position_size_eur,
            "stop_loss": instruction.stop_loss,
            "take_profit": instruction.take_profit,
            "requires_user_confirmation": True,
        }
