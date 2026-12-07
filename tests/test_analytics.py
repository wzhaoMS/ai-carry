from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from ai_carry.broadcast.analytics import StreamAnalyticsTracker
from ai_carry.config import Settings
from ai_carry.core.models import GameSnapshot, PlayerStatus
from ai_carry.server import create_app


def _snap_1v7(ko_count: int = 0, elapsed_s: float = 120.0, match_over: bool = False) -> GameSnapshot:
    players = [
        PlayerStatus(
            slot=0,
            id="p0",
            name_zh="我方·苏俄",
            name_en="Soviet",
            faction_zh="苏俄",
            faction_en="Soviet",
            color_name_zh="红",
            color_name_en="Red",
            color_hex="#ef4444",
            alive=True,
            is_self=True,
        )
    ]
    for idx in range(1, 8):
        players.append(
            PlayerStatus(
                slot=idx,
                id=f"p{idx}",
                name_zh=f"敌{idx}",
                name_en=f"E{idx}",
                faction_zh="盟军",
                faction_en="Allied",
                color_name_zh="蓝",
                color_name_en="Blue",
                color_hex="#3b82f6",
                alive=(idx > ko_count),
                is_self=False,
            )
        )
    return GameSnapshot(
        adapter="ra2_web",
        match_number=1,
        elapsed_s=elapsed_s,
        match_over=match_over,
        players=players,
    )


def test_stream_analytics_gauntlet_and_experiments(tmp_path: Path) -> None:
    snap_holder = [_snap_1v7(ko_count=2, elapsed_s=185.0)]
    tracker = StreamAnalyticsTracker(
        data_dir=tmp_path,
        get_channel=lambda: ("twitch", "zwayhoho"),
        get_snapshot=lambda: snap_holder[0],
    )
    exp = tracker.register_experiment(
        "1v7 IMPOSSIBLE GAUNTLET! Can Local DeepSeek Survive?!",
        variant="V1",
        note="Launch viral hook",
    )
    assert exp.variant == "V1"

    tracker.record_chat("viewer_a", is_vote=True)
    tracker.record_chat("viewer_b", is_vote=False)
    tracker.update_gauntlet_from_snapshot(snap_holder[0], match_ended=False, won=False)

    st = tracker.export_state()
    assert st.gauntlet_mode == "1v7"
    assert st.current_ko == 2
    assert st.best_ko == 2
    assert st.unique_chatters == 2
    assert len(st.experiments) == 1
    assert st.experiments[0].chat_messages == 2
    assert st.experiments[0].votes == 1

    # Persisted cleanly across restarts
    snap_holder[0] = _snap_1v7(ko_count=7, elapsed_s=420.0, match_over=True)
    tracker.update_gauntlet_from_snapshot(snap_holder[0], match_ended=True, won=True)

    reloaded = StreamAnalyticsTracker(
        data_dir=tmp_path,
        get_channel=lambda: ("twitch", "zwayhoho"),
        get_snapshot=lambda: snap_holder[0],
    )
    rst = reloaded.export_state()
    assert rst.best_ko == 7
    assert rst.gauntlet_wins == 1
    assert rst.attempts == 2
    assert rst.longest_survival_s == 420.0


def test_analytics_api_and_viewer_fame_highlight(tmp_path: Path) -> None:
    settings = Settings(llm_enabled=False, data_dir=tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # Register A/B title experiment
        r = client.post(
            "/api/analytics/experiment",
            json={"variant": "V2", "title": "1v7 Gauntlet Hook Test", "note": "CTR test"},
        )
        assert r.status_code == 200
        assert r.json()["experiment"]["variant"] == "V2"

        # Real viewer chat vote triggers Viewer Fame highlight & increments unique_chatters
        c = client.post(
            "/api/chat/ingest",
            json={"platform": "twitch", "user": "CommanderJoe", "text": "3 ALL-OUT ATTACK!"},
        )
        assert c.status_code == 200

        an = client.get("/api/analytics").json()
        assert an["unique_chatters"] == 1
        assert an["experiments"][-1]["votes"] == 1

        st = client.get("/api/state").json()
        assert any("CommanderJoe" in h["title_en"] for h in st["highlights"])


def test_gauntlet_counts_preserved_when_engine_drops_defeated_players(tmp_path: Path) -> None:
    snap_holder = [_snap_1v7(ko_count=0, elapsed_s=30.0)]
    tracker = StreamAnalyticsTracker(
        data_dir=tmp_path,
        get_channel=lambda: ("twitch", "zwayhoho"),
        get_snapshot=lambda: snap_holder[0],
    )
    tracker.update_gauntlet_from_snapshot(snap_holder[0])
    assert tracker.export_state().gauntlet_mode == "1v7"
    assert tracker.export_state().current_ko == 0

    # Simulate an engine dropping 5 eliminated enemies from players[]
    shrunk = _snap_1v7(ko_count=0, elapsed_s=300.0)
    shrunk.players = [shrunk.players[0], shrunk.players[6], shrunk.players[7]]
    snap_holder[0] = shrunk
    tracker.update_gauntlet_from_snapshot(shrunk)

    st = tracker.export_state()
    assert st.gauntlet_mode == "1v7"
    assert st.total_enemies == 7
    assert st.current_ko == 5
    assert st.best_ko == 5

