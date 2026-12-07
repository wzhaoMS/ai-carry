from __future__ import annotations

import pytest
from pydantic import ValidationError

from ai_carry.brain.votes import TacticalVoteManager
from ai_carry.core.models import MatchRules, TacticId


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        ("1", TacticId.FOCUS_TURRETS),
        ("2", TacticId.RAID_ECONOMY),
        ("3", TacticId.ALL_OUT_ATTACK),
        ("4", TacticId.FRONTLINE_FOCUS),
        ("focus_turrets", TacticId.FOCUS_TURRETS),
        ("RAID_ECONOMY", TacticId.RAID_ECONOMY),
        ("all_out_attack", TacticId.ALL_OUT_ATTACK),
        ("frontline_focus", TacticId.FRONTLINE_FOCUS),
        ("优先拆塔", TacticId.FOCUS_TURRETS),
        ("断敌经济", TacticId.RAID_ECONOMY),
        ("全军总攻", TacticId.ALL_OUT_ATTACK),
        ("前线集火", TacticId.FRONTLINE_FOCUS),
        ("Focus Turrets", TacticId.FOCUS_TURRETS),
        ("raid economy", TacticId.RAID_ECONOMY),
        ("All-Out Attack", TacticId.ALL_OUT_ATTACK),
        ("  FRONTLINE FOCUS  ", TacticId.FRONTLINE_FOCUS),
    ],
)
def test_cast_vote_accepts_number_id_cn_and_en_labels(choice: str, expected: TacticId) -> None:
    mgr = TacticalVoteManager()
    tactic, count = mgr.cast_vote(choice)
    assert tactic is expected
    assert count == 1
    assert mgr.total_votes() == 1


@pytest.mark.parametrize("bad_choice", ["", "   ", "0", "5", "6", "defend_base", "boom_economy", "nuke_everything"])
def test_cast_vote_rejects_invalid_and_non_votable_choices(bad_choice: str) -> None:
    mgr = TacticalVoteManager()
    with pytest.raises(ValueError, match="Unknown tactical vote choice"):
        mgr.cast_vote(bad_choice)
    assert mgr.total_votes() == 0
    assert mgr.leading_tactic() is None


def test_leading_tactic_tie_breaks_toward_most_recent_vote(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _FakeClock(1000.0)
    monkeypatch.setattr("ai_carry.brain.votes.time.monotonic", clock)

    mgr = TacticalVoteManager(window_s=60.0)
    assert mgr.leading_tactic() is None

    mgr.cast_vote("1")  # t=1000
    assert mgr.leading_tactic() is TacticId.FOCUS_TURRETS

    clock.advance(1.0)
    mgr.cast_vote("2")  # t=1001, tied 1-1 -> option 2 is newer
    assert mgr.leading_tactic() is TacticId.RAID_ECONOMY

    clock.advance(1.0)
    mgr.cast_vote("1")  # t=1002, option 1 leads 2-1
    assert mgr.leading_tactic() is TacticId.FOCUS_TURRETS

    clock.advance(1.0)
    mgr.cast_vote("2")  # t=1003, tied 2-2 -> option 2 is newer
    assert mgr.leading_tactic() is TacticId.RAID_ECONOMY

    clock.advance(1.0)
    mgr.cast_vote("3")  # t=1004, only 1 vote -> option 2 still leads 2-2-1
    assert mgr.leading_tactic() is TacticId.RAID_ECONOMY


def test_vote_window_rollover_and_manual_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _FakeClock(500.0)
    monkeypatch.setattr("ai_carry.brain.votes.time.monotonic", clock)

    mgr = TacticalVoteManager(window_s=30.0)
    mgr.cast_vote("3")
    mgr.cast_vote("3")

    clock.advance(29.9)
    assert mgr.maybe_roll_window() is False
    assert mgr.total_votes() == 2
    assert mgr.leading_tactic() is TacticId.ALL_OUT_ATTACK

    clock.advance(0.2)
    assert mgr.maybe_roll_window() is True
    assert mgr.total_votes() == 0
    assert mgr.leading_tactic() is None

    # Subsequent roll before another full window should not roll again
    mgr.cast_vote("4")
    clock.advance(5.0)
    assert mgr.maybe_roll_window() is False
    assert mgr.total_votes() == 1

    mgr.reset()
    assert mgr.total_votes() == 0
    assert mgr.leading_tactic() is None


def test_export_state_marks_active_tactic_and_preserves_counts() -> None:
    mgr = TacticalVoteManager()
    mgr.cast_vote("1")
    mgr.cast_vote("1")
    mgr.cast_vote("4")

    exported = mgr.export_state(TacticId.FRONTLINE_FOCUS)
    by_key = {opt.key: opt for opt in exported}
    assert set(by_key.keys()) == {"1", "2", "3", "4"}
    assert by_key["1"].votes == 2
    assert by_key["1"].active is False
    assert by_key["4"].votes == 1
    assert by_key["4"].active is True

    # Non-votable active tactics (e.g. DEFEND_BASE) leave all 4 vote buttons inactive
    exported_defend = mgr.export_state(TacticId.DEFEND_BASE)
    assert all(not opt.active for opt in exported_defend)


def test_match_rules_validation_bounds() -> None:
    with pytest.raises(ValidationError):
        MatchRules(cash_floor=-1)
    with pytest.raises(ValidationError):
        MatchRules(prod_multiplier=0.5)
    with pytest.raises(ValidationError):
        MatchRules(prod_multiplier=5.0)
    with pytest.raises(ValidationError):
        MatchRules(game_speed=0.1)
