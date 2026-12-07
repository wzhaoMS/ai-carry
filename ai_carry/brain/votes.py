from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from ai_carry.core.models import TACTIC_LABELS, VOTE_KEY_TO_TACTIC, TacticId, VoteOptionState


class TacticalVoteManager:
    """Manages interactive 1/2/3/4 tactical voting (chat / click / keyboard)."""

    def __init__(self, window_s: float = 45.0) -> None:
        self.window_s = window_s
        self.vote_round: int = 1
        self._counts: Dict[TacticId, int] = {t: 0 for t in VOTE_KEY_TO_TACTIC.values()}
        self._last_vote_ts: Dict[TacticId, float] = {}
        self._window_start = time.monotonic()

    def cast_vote(self, choice: str) -> Tuple[TacticId, int]:
        norm = str(choice or "").strip().lower()
        tactic: Optional[TacticId] = None
        if norm in VOTE_KEY_TO_TACTIC:
            tactic = VOTE_KEY_TO_TACTIC[norm]
        else:
            for tid in VOTE_KEY_TO_TACTIC.values():
                if norm == tid.value or norm in {TACTIC_LABELS[tid]["zh"], TACTIC_LABELS[tid]["en"].lower()}:
                    tactic = tid
                    break
        if tactic is None:
            raise ValueError(f"Unknown tactical vote choice: {choice!r} (expected 1-4 or tactic id)")

        self._counts[tactic] = self._counts.get(tactic, 0) + 1
        self._last_vote_ts[tactic] = time.monotonic()
        return tactic, self._counts[tactic]

    def leading_tactic(self) -> Optional[TacticId]:
        best_tactic: Optional[TacticId] = None
        best_votes = 0
        best_ts = -1.0
        for tid, cnt in self._counts.items():
            ts = self._last_vote_ts.get(tid, 0.0)
            if cnt > best_votes or (cnt > 0 and cnt == best_votes and ts > best_ts):
                best_votes = cnt
                best_tactic = tid
                best_ts = ts
        return best_tactic

    def remaining_s(self) -> float:
        elapsed = max(0.0, time.monotonic() - self._window_start)
        return max(0.0, round(self.window_s - elapsed, 1))

    def last_vote_mono(self) -> float:
        return max(self._last_vote_ts.values(), default=0.0)

    def roll_window_with_winner(self) -> Tuple[bool, Optional[TacticId], int, float]:
        now = time.monotonic()
        if now - self._window_start >= self.window_s:
            winner = self.leading_tactic()
            total = self.total_votes()
            last_ts = self.last_vote_mono()
            self.vote_round += 1
            self.reset()
            return True, winner, total, last_ts
        return False, None, 0, 0.0

    def maybe_roll_window(self) -> bool:
        rolled, _, _, _ = self.roll_window_with_winner()
        return rolled

    def reset(self) -> None:
        self._counts = {t: 0 for t in VOTE_KEY_TO_TACTIC.values()}
        self._last_vote_ts.clear()
        self._window_start = time.monotonic()

    def total_votes(self) -> int:
        return sum(self._counts.values())

    def export_state(self, active_tactic: TacticId) -> List[VoteOptionState]:
        return [
            VoteOptionState(
                key=key,
                tactic=tid,
                label_zh=TACTIC_LABELS[tid]["zh"],
                label_en=TACTIC_LABELS[tid]["en"],
                votes=self._counts.get(tid, 0),
                active=(tid == active_tactic),
            )
            for key, tid in VOTE_KEY_TO_TACTIC.items()
        ]
