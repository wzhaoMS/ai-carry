from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

from ai_carry.brain.llm_commander import LocalLLMCommander, parse_commander_json
from ai_carry.brain.votes import TacticalVoteManager
from ai_carry.config import Settings
from ai_carry.core.models import GameSnapshot, PlayerStatus, TacticId


# ---------------------------------------------------------------------------
# parse_commander_json tests
# ---------------------------------------------------------------------------


def test_parse_commander_json_plain_and_fenced_and_deepseek_think() -> None:
    plain = '{"tactic": "focus_turrets", "production_focus": "v3"}'
    assert parse_commander_json(plain) == {"tactic": "focus_turrets", "production_focus": "v3"}

    fenced = 'Sure, here is my plan:\n```json\n{"tactic": "raid_economy", "production_focus": "rhino"}\n```'
    assert parse_commander_json(fenced) == {"tactic": "raid_economy", "production_focus": "rhino"}

    deepseek_think = (
        "<think>\nLet me analyze enemy Prism Towers and Rocketeers {draft: ignore}.\n"
        "They have 4 turrets so V3 + focus_turrets is best.\n</think>\n"
        '```json\n{"tactic": "focus_turrets", "production_focus": "v3", "commentary_zh": "优先拆塔！"}\n```'
    )
    parsed = parse_commander_json(deepseek_think)
    assert parsed is not None
    assert parsed["tactic"] == "focus_turrets"
    assert parsed["production_focus"] == "v3"
    assert parsed["commentary_zh"] == "优先拆塔！"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no json anywhere here",
        "<think>still thinking without json</think> plain prose",
        '{"tactic": "focus_turrets", broken',
        '["array", "not", "object"]',
    ],
)
def test_parse_commander_json_returns_none_for_malformed_inputs(raw: str) -> None:
    assert parse_commander_json(raw) is None


# ---------------------------------------------------------------------------
# LocalLLMCommander.decide tests
# ---------------------------------------------------------------------------


def _sample_snapshot() -> GameSnapshot:
    return GameSnapshot(
        match_number=3,
        map_name="Rekoool fast (2-6)",
        elapsed_s=95.0,
        cash=8400,
        power_provided=300,
        power_used=180,
        refineries=2,
        harvesters=2,
        armor_count=12,
        losses_own=4,
        losses_enemy=16,
        players=[
            PlayerStatus(
                slot=0,
                id="self",
                name_zh="我方·苏俄",
                name_en="Soviet (AI)",
                faction_zh="苏俄",
                faction_en="Soviet",
                color_name_zh="红",
                color_name_en="Red",
                color_hex="#ef4444",
                alive=True,
                is_self=True,
            ),
            PlayerStatus(
                slot=1,
                id="enemy1",
                name_zh="敌1·韩国",
                name_en="Enemy 1 · Korea",
                faction_zh="韩国",
                faction_en="Korea",
                color_name_zh="黄",
                color_name_en="Yellow",
                color_hex="#eab308",
                alive=False,
                is_self=False,
            ),
        ],
    )


@pytest.mark.asyncio
async def test_commander_decide_valid_deepseek_response_coerces_and_truncates(tmp_path: Path) -> None:
    captured_requests: List[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        content = (
            "<think>Evaluate armor advantage and turrets.</think>\n"
            + json.dumps(
                {
                    "tactic": "focus_turrets",
                    "production_focus": "V3",
                    "commentary_zh": "天" * 120,
                    "commentary_en": "E" * 200,
                    "reasoning": "R" * 250,
                }
            )
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    settings = Settings(
        llm_enabled=True,
        llm_base_url="http://127.0.0.1:8080/v1",
        llm_api_key="test-key",
        llm_model="deepseek-v4.1-flash",
        data_dir=tmp_path,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cmd = LocalLLMCommander(settings, client=client)
        votes = TacticalVoteManager().export_state(TacticId.FRONTLINE_FOCUS)
        dec = await cmd.decide(_sample_snapshot(), votes, "", TacticId.FRONTLINE_FOCUS)

    assert len(captured_requests) == 1
    assert captured_requests[0]["url"] == "http://127.0.0.1:8080/v1/chat/completions"
    assert captured_requests[0]["auth"] == "Bearer test-key"
    assert captured_requests[0]["body"]["model"] == "deepseek-v4.1-flash"

    assert cmd.last_ok is True
    assert cmd.last_error == ""
    assert dec.source == "deepseek"
    assert dec.tactic is TacticId.FOCUS_TURRETS
    assert dec.production_focus == "v3"
    assert len(dec.commentary_zh) == 80
    assert len(dec.commentary_en) == 120
    assert len(dec.reasoning) == 180


@pytest.mark.asyncio
async def test_commander_decide_coerces_invalid_tactic_and_prod_from_llm(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        content = json.dumps(
            {
                "tactic": "invented_tactic",
                "production_focus": "kirov_blimp",
                "commentary_zh": "持续推进",
                "commentary_en": "Keep pushing",
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    settings = Settings(llm_enabled=True, data_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cmd = LocalLLMCommander(settings, client=client)
        votes = TacticalVoteManager().export_state(TacticId.RAID_ECONOMY)
        dec = await cmd.decide(_sample_snapshot(), votes, "", TacticId.RAID_ECONOMY)

    assert cmd.last_ok is True
    assert dec.source == "deepseek"
    assert dec.tactic is TacticId.RAID_ECONOMY
    assert dec.production_focus == "apocalypse"


@pytest.mark.asyncio
async def test_commander_decide_graceful_fallback_on_non_json_and_http_500(tmp_path: Path) -> None:
    def non_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "sorry I forgot JSON"}}]})

    settings = Settings(llm_enabled=True, data_dir=tmp_path)
    votes = TacticalVoteManager().export_state(TacticId.FRONTLINE_FOCUS)

    async with httpx.AsyncClient(transport=httpx.MockTransport(non_json_handler)) as client:
        cmd = LocalLLMCommander(settings, client=client)
        dec = await cmd.decide(_sample_snapshot(), votes, "先拆塔", TacticId.FRONTLINE_FOCUS)

    assert cmd.last_ok is False
    assert "Non-JSON" in cmd.last_error
    assert dec.source == "fallback"
    assert dec.tactic is TacticId.FOCUS_TURRETS

    def error_500_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_500_handler)) as client:
        cmd2 = LocalLLMCommander(settings, client=client)
        dec2 = await cmd2.decide(_sample_snapshot(), votes, "全军总攻", TacticId.FRONTLINE_FOCUS)

    assert cmd2.last_ok is False
    assert "500" in cmd2.last_error
    assert dec2.source == "fallback"
    assert dec2.tactic is TacticId.ALL_OUT_ATTACK


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("directive", "expected_tactic", "expected_prod"),
    [
        ("优先拆塔，拔掉光棱", TacticId.FOCUS_TURRETS, "v3"),
        ("Focus enemy Prism turrets first", TacticId.FOCUS_TURRETS, "v3"),
        ("断敌经济，打掉矿车", TacticId.RAID_ECONOMY, "rhino"),
        ("切矿，抓采矿车", TacticId.RAID_ECONOMY, "rhino"),
        ("Raid enemy harvesters now", TacticId.RAID_ECONOMY, "rhino"),
        ("全军总攻，直接推平", TacticId.ALL_OUT_ATTACK, "apocalypse"),
        ("果断总攻", TacticId.ALL_OUT_ATTACK, "apocalypse"),
        ("果断推平对手", TacticId.ALL_OUT_ATTACK, "apocalypse"),
        ("All-out rush into their base", TacticId.ALL_OUT_ATTACK, "apocalypse"),
        ("稳守基地，注意回防", TacticId.DEFEND_BASE, "flak"),
        ("Defend and hold the base", TacticId.DEFEND_BASE, "flak"),
        ("先发育，暂不推进", TacticId.BOOM_ECONOMY, "rhino"),
        ("先补矿发育", TacticId.BOOM_ECONOMY, "rhino"),
        ("Boom up before attacking", TacticId.BOOM_ECONOMY, "rhino"),
    ],
)
async def test_commander_human_directive_fallback_routing(
    tmp_path: Path,
    directive: str,
    expected_tactic: TacticId,
    expected_prod: str,
) -> None:
    settings = Settings(llm_enabled=False, data_dir=tmp_path)
    cmd = LocalLLMCommander(settings)
    votes = TacticalVoteManager().export_state(TacticId.FRONTLINE_FOCUS)
    dec = await cmd.decide(_sample_snapshot(), votes, directive, TacticId.FRONTLINE_FOCUS)

    assert dec.source == "fallback"
    assert dec.tactic is expected_tactic
    assert dec.production_focus == expected_prod


# ---------------------------------------------------------------------------
# Lesson persistence tests
# ---------------------------------------------------------------------------


def test_record_match_lesson_atomic_persistence_reload_and_cap(tmp_path: Path) -> None:
    settings = Settings(llm_enabled=False, data_dir=tmp_path)
    cmd = LocalLLMCommander(settings)
    snap = _sample_snapshot()

    entry = cmd.record_match_lesson(snap, TacticId.ALL_OUT_ATTACK)
    lessons_file = tmp_path / "lessons.json"
    tmp_file = tmp_path / "lessons.tmp"

    assert lessons_file.exists()
    assert not tmp_file.exists()
    assert entry["won"] is True
    assert entry["kd_ratio"] == 4.0
    assert entry["closing_tactic"] == "all_out_attack"

    # Reload in a brand-new commander instance and verify lessons appear in brief
    reloaded = LocalLLMCommander(settings)
    assert len(reloaded.lessons) == 1
    assert reloaded.lessons[0]["match"] == 3
    brief = reloaded.build_brief(snap, TacticalVoteManager().export_state(TacticId.ALL_OUT_ATTACK), "", TacticId.ALL_OUT_ATTACK)
    assert "Match #3 WIN" in brief

    # Verify history is capped to the 12 most recent lessons
    for i in range(4, 20):
        s = _sample_snapshot()
        s.match_number = i
        reloaded.record_match_lesson(s, TacticId.FOCUS_TURRETS)

    final_cmd = LocalLLMCommander(settings)
    assert len(final_cmd.lessons) == 12
    assert [l["match"] for l in final_cmd.lessons] == list(range(8, 20))


def test_record_match_lesson_survives_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(llm_enabled=False, data_dir=tmp_path)
    cmd = LocalLLMCommander(settings)
    snap = _sample_snapshot()

    def _fail_replace(_src: Any, _dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("ai_carry.brain.llm_commander.os.replace", _fail_replace)
    entry = cmd.record_match_lesson(snap, TacticId.ALL_OUT_ATTACK)

    assert entry["match"] == 3
    assert len(cmd.lessons) == 1
