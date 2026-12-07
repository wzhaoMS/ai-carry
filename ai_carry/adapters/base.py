from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List

from ai_carry.core.models import GameCommand, GameSnapshot, MatchRules


class GameAdapter(ABC):
    """Game-agnostic adapter contract for plugging any RTS or desktop game into AI Carry."""

    game_id: str = "generic"
    adapter_name: str = "base"

    @abstractmethod
    def snapshot(self) -> GameSnapshot:
        """Return the latest fog-safe structured battlefield snapshot."""

    @abstractmethod
    def apply_commands(self, commands: List[GameCommand]) -> int:
        """Execute structured commands against the game engine and return accepted count."""

    @abstractmethod
    def step(self, dt: float) -> None:
        """Advance simulation/bookkeeping by dt seconds (no-op for external live engines)."""

    @abstractmethod
    def set_rules(self, rules: MatchRules) -> None:
        """Update match modifiers (fair mode, cash floor, production multiplier, auto rematch)."""

    @abstractmethod
    def reset_match(self, increment_match: bool = True) -> None:
        """Start a fresh match."""
