"""Universal MCP Server (ai-carry-mcp) for AI Carry.

Allows any MCP-compatible agent (GitHub Copilot, Claude Desktop / Claude Code,
OpenAI Codex CLI, Cursor, OpenClaw, or custom agents) to inspect fog-safe
battlefield telemetry, issue strategic tactics, and execute direct micro orders
against a running AI Carry server (default: http://127.0.0.1:8790).
"""

import argparse
import asyncio
import logging
import os
import sys
from typing import Any

import httpx

try:
    from mcp.server.fastmcp import FastMCP  # mcp 1.x
except ImportError:  # pragma: no cover - exercised on mcp 2.x
    from mcp.server.mcpserver import MCPServer as FastMCP  # mcp 2.x

DEFAULT_AI_CARRY_URL = "http://127.0.0.1:8790"
DEFAULT_HTTP_TIMEOUT_S = 10.0

VALID_TACTICS = frozenset(
    {
        "focus_turrets",
        "raid_economy",
        "all_out_attack",
        "frontline_focus",
        "defend_base",
        "boom_economy",
    }
)
VALID_PRODUCTION_FOCUS = frozenset({"apocalypse", "rhino", "flak", "v3"})
VALID_ORDER_KINDS = frozenset({"order_units", "retreat_units", "queue_production", "focus_camera"})
VALID_ADAPTER_MODES = frozenset({"sim_ra2", "ra2_web", "openra_tcp"})
MAX_ORDER_BATCH = 32

_MCP_INSTRUCTIONS = (
    "You are commanding AI Carry (Red Alert 2 / OpenRA / Sandbox). "
    "Start with get_unit_guide() and get_post_match_lessons(), then loop on "
    "get_battlefield_state() -> set_tactic() / issue_unit_orders(). "
    "MCV/SMCV/AMCV and support units are strictly protected server-side; "
    "never issue combat or retreat orders on them."
)

# Optional overrides for CLI --url or in-process ASGI tests
_base_url_override: str | None = None
_http_transport: httpx.AsyncBaseTransport | None = None

mcp = FastMCP("ai-carry", instructions=_MCP_INSTRUCTIONS)


def get_base_url() -> str:
    """Resolve target AI Carry HTTP base URL."""
    raw = _base_url_override if _base_url_override is not None else os.getenv("AI_CARRY_URL", DEFAULT_AI_CARRY_URL)
    cleaned = (raw or DEFAULT_AI_CARRY_URL).strip().rstrip("/")
    return cleaned or DEFAULT_AI_CARRY_URL


def _make_client() -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "base_url": get_base_url(),
        "timeout": float(os.getenv("AI_CARRY_MCP_TIMEOUT_S", str(DEFAULT_HTTP_TIMEOUT_S))),
    }
    if _http_transport is not None:
        kwargs["transport"] = _http_transport
    return httpx.AsyncClient(**kwargs)


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and "detail" in body:
            detail = body["detail"]
            if isinstance(detail, str):
                return detail
            return str(detail)
    except Exception:
        pass
    return (resp.text or f"HTTP {resp.status_code}").strip()[:300]


async def _api_request(
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = get_base_url()
    try:
        async with _make_client() as client:
            resp = await client.request(method, path, json=json_body)
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Cannot connect to AI Carry at {url}. "
            "Start it first with: uv run --python 3.12 ai-carry --no-llm"
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Timed out talking to AI Carry at {url}{path}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"HTTP error calling AI Carry ({url}{path}): {exc}") from exc

    if 400 <= resp.status_code < 500:
        detail = _extract_error_detail(resp)
        raise ValueError(f"AI Carry rejected {method} {path} (HTTP {resp.status_code}): {detail}")
    if resp.status_code >= 500:
        detail = _extract_error_detail(resp)
        raise RuntimeError(f"AI Carry server error on {method} {path} (HTTP {resp.status_code}): {detail}")

    data = resp.json()
    if not isinstance(data, dict):
        return {"result": data}
    return data


def _compact_unit(unit: dict[str, Any], include_owner: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": unit.get("id"),
        "code": unit.get("code"),
        "name_en": unit.get("name_en"),
        "category": unit.get("category"),
        "x": round(float(unit.get("x", 0.0)), 1),
        "y": round(float(unit.get("y", 0.0)), 1),
        "hp": round(float(unit.get("hp", 0.0)), 1),
        "max_hp": round(float(unit.get("max_hp", 0.0)), 1),
    }
    if include_owner:
        entry["owner"] = unit.get("owner")
    else:
        entry["retreating"] = bool(unit.get("retreating", False))
        if unit.get("target_id") is not None:
            entry["target_id"] = unit.get("target_id")
    return entry


def _compact_building(building: dict[str, Any], include_owner: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": building.get("id"),
        "code": building.get("code"),
        "name_en": building.get("name_en"),
        "category": building.get("category"),
        "x": round(float(building.get("x", 0.0)), 1),
        "y": round(float(building.get("y", 0.0)), 1),
        "hp": round(float(building.get("hp", 0.0)), 1),
        "max_hp": round(float(building.get("max_hp", 0.0)), 1),
    }
    if include_owner:
        entry["owner"] = building.get("owner")
    return entry


@mcp.tool()
async def get_battlefield_state(include_units: bool = True, max_units: int = 40) -> dict[str, Any]:
    """Return structured, fog-safe battlefield telemetry from the running AI Carry server.

    Includes economy (cash, power, refineries, harvesters), own units & buildings,
    visible enemies & enemy buildings, losses, active engagement, active tactic,
    audience votes, recent commander commentary, adapter mode, and engine status.
    """
    clamped_max = max(1, min(200, int(max_units)))
    state, health = await asyncio.gather(
        _api_request("GET", "/api/state"),
        _api_request("GET", "/api/health"),
    )
    snap = state.get("snapshot") or {}
    adapter_mode = state.get("adapter_mode", "sim_ra2")
    ra2_connected = bool(state.get("ra2_engine_connected", False))
    openra_connected = bool(health.get("openra_connected", False))
    if adapter_mode == "ra2_web":
        engine_connected = ra2_connected
    elif adapter_mode == "openra_tcp":
        engine_connected = openra_connected
    else:
        engine_connected = True

    own_units_raw = snap.get("own_units") or []
    own_buildings_raw = snap.get("own_buildings") or []
    enemies_raw = snap.get("visible_enemies") or []
    enemy_buildings_raw = snap.get("visible_enemy_buildings") or []

    power_provided = int(snap.get("power_provided", 0))
    power_used = int(snap.get("power_used", 0))
    decision = state.get("decision") or {}
    logs = state.get("logs") or []

    result: dict[str, Any] = {
        "adapter_mode": adapter_mode,
        "engine_connected": engine_connected,
        "ra2_engine_connected": ra2_connected,
        "openra_connected": openra_connected,
        "fog_safe": bool(snap.get("fog_safe", True)),
        "match": {
            "game": snap.get("game", "red_alert_2"),
            "match_number": int(snap.get("match_number", 1)),
            "map_name": snap.get("map_name", ""),
            "mode_label_en": snap.get("mode_label_en", ""),
            "mode_label_zh": snap.get("mode_label_zh", ""),
            "tick": int(snap.get("tick", 0)),
            "elapsed_s": round(float(snap.get("elapsed_s", 0.0)), 1),
            "map_width": float(snap.get("map_width", 100.0)),
            "map_height": float(snap.get("map_height", 100.0)),
            "match_over": bool(snap.get("match_over", False)),
            "winner_en": snap.get("winner_en", ""),
            "winner_zh": snap.get("winner_zh", ""),
            "rules": snap.get("rules") or {},
        },
        "economy": {
            "cash": int(snap.get("cash", 0)),
            "power_provided": power_provided,
            "power_used": power_used,
            "power_surplus": power_provided - power_used,
            "low_power": power_provided < power_used,
            "refineries": int(snap.get("refineries", 0)),
            "harvesters": int(snap.get("harvesters", 0)),
        },
        "forces_summary": {
            "own_units_total": len(own_units_raw),
            "own_armor": int(snap.get("armor_count", 0)),
            "own_buildings_total": len(own_buildings_raw),
            "visible_enemies_total": len(enemies_raw),
            "visible_enemy_air": sum(1 for u in enemies_raw if u.get("category") == "air"),
            "visible_enemy_buildings_total": len(enemy_buildings_raw),
            "visible_enemy_turrets": sum(1 for b in enemy_buildings_raw if b.get("category") == "defense"),
            "losses_own": int(snap.get("losses_own", 0)),
            "losses_enemy": int(snap.get("losses_enemy", 0)),
        },
        "players": [
            {
                "slot": p.get("slot"),
                "id": p.get("id"),
                "name_en": p.get("name_en"),
                "faction_en": p.get("faction_en"),
                "color_name_en": p.get("color_name_en"),
                "alive": bool(p.get("alive", True)),
                "is_self": bool(p.get("is_self", False)),
                "kills": int(p.get("kills", 0)),
                "losses": int(p.get("losses", 0)),
            }
            for p in (snap.get("players") or [])
        ],
        "engagement": snap.get("engagement") or {},
        "tactic": {
            "active_tactic": state.get("active_tactic", "frontline_focus"),
            "active_tactic_en": state.get("active_tactic_en", ""),
            "active_tactic_zh": state.get("active_tactic_zh", ""),
            "production_focus": decision.get("production_focus", "apocalypse"),
            "user_directive": state.get("user_directive", ""),
            "decision": {
                "source": decision.get("source", ""),
                "model": decision.get("model", ""),
                "commentary_en": decision.get("commentary_en", ""),
                "commentary_zh": decision.get("commentary_zh", ""),
                "reasoning": decision.get("reasoning", ""),
            },
        },
        "votes": state.get("votes") or [],
        "lessons_count": int(state.get("lessons_count", 0)),
        "recent_commentary": [
            {
                "kind": entry.get("kind", "event"),
                "text_en": entry.get("text_en", ""),
                "text_zh": entry.get("text_zh", ""),
                "detail": entry.get("detail", ""),
            }
            for entry in logs[-8:]
        ],
        "units_included": bool(include_units),
    }

    if include_units:
        result["own_units"] = [_compact_unit(u) for u in own_units_raw[:clamped_max]]
        result["own_units_truncated"] = max(0, len(own_units_raw) - clamped_max)
        result["own_buildings"] = [_compact_building(b) for b in own_buildings_raw[:clamped_max]]
        result["visible_enemies"] = [_compact_unit(u, include_owner=True) for u in enemies_raw[:clamped_max]]
        result["visible_enemies_truncated"] = max(0, len(enemies_raw) - clamped_max)
        result["visible_enemy_buildings"] = [
            _compact_building(b, include_owner=True) for b in enemy_buildings_raw[:clamped_max]
        ]
    else:
        result["own_units"] = []
        result["own_units_truncated"] = len(own_units_raw)
        result["own_buildings"] = []
        result["visible_enemies"] = []
        result["visible_enemies_truncated"] = len(enemies_raw)
        result["visible_enemy_buildings"] = []

    return result


@mcp.tool()
async def set_tactic(
    tactic: str,
    production_focus: str = "apocalypse",
    commentary_zh: str = "",
    commentary_en: str = "",
    reasoning: str = "",
) -> dict[str, Any]:
    """Directly set the active strategic tactic and production priority, update War Room HUD commentary, and wake the fast tactical loop immediately.

    Valid tactics: focus_turrets, raid_economy, all_out_attack, frontline_focus, defend_base, boom_economy.
    Valid production_focus: apocalypse, rhino, flak, v3.
    """
    tactic_norm = (tactic or "").strip().lower()
    if tactic_norm not in VALID_TACTICS:
        raise ValueError(f"Invalid tactic {tactic!r}. Must be one of: {', '.join(sorted(VALID_TACTICS))}")

    prod_norm = (production_focus or "apocalypse").strip().lower()
    if prod_norm not in VALID_PRODUCTION_FOCUS:
        raise ValueError(
            f"Invalid production_focus {production_focus!r}. "
            f"Must be one of: {', '.join(sorted(VALID_PRODUCTION_FOCUS))}"
        )

    payload = {
        "tactic": tactic_norm,
        "production_focus": prod_norm,
        "commentary_zh": commentary_zh[:120],
        "commentary_en": commentary_en[:180],
        "reasoning": reasoning[:240],
    }
    return await _api_request("POST", "/api/tactic", json_body=payload)


@mcp.tool()
async def send_commander_override(instruction: str) -> dict[str, Any]:
    """Send a natural-language Chinese or English strategic directive into AI Carry (POST /api/command)."""
    clean = (instruction or "").strip()
    if not clean:
        raise ValueError("instruction cannot be empty")
    if len(clean) > 400:
        raise ValueError("instruction must be 400 characters or fewer")
    return await _api_request("POST", "/api/command", json_body={"text": clean})


@mcp.tool()
async def cast_tactical_vote(choice: str) -> dict[str, Any]:
    """Cast a 1-4 tactical vote (or tactic ID / Chinese / English label) via POST /api/vote.

    Choices: '1' (focus_turrets), '2' (raid_economy), '3' (all_out_attack), '4' (frontline_focus).
    """
    clean = (choice or "").strip()
    if not clean:
        raise ValueError("choice cannot be empty")
    return await _api_request("POST", "/api/vote", json_body={"choice": clean})


@mcp.tool()
async def issue_unit_orders(orders: list[dict[str, Any]]) -> dict[str, Any]:
    """Send direct micro unit orders to AI Carry (POST /api/orders).

    Allowed order kinds: 'order_units', 'retreat_units', 'queue_production', 'focus_camera'.
    Maximum 32 orders per call. Combat/retreat orders on MCV/SMCV/AMCV or support units
    are strictly rejected server-side.
    """
    if not isinstance(orders, list) or len(orders) == 0:
        raise ValueError("orders must be a non-empty list of order objects")
    if len(orders) > MAX_ORDER_BATCH:
        raise ValueError(f"Batch too large: {len(orders)} orders exceeds maximum of {MAX_ORDER_BATCH}")

    for idx, item in enumerate(orders):
        if not isinstance(item, dict):
            raise ValueError(f"Order at index {idx} must be a JSON object")
        kind = item.get("kind")
        if kind not in VALID_ORDER_KINDS:
            raise ValueError(
                f"Invalid order kind {kind!r} at index {idx}. "
                f"Allowed kinds: {', '.join(sorted(VALID_ORDER_KINDS))}"
            )

    return await _api_request("POST", "/api/orders", json_body={"orders": orders})


@mcp.tool()
async def configure_match(
    adapter_mode: str = "",
    fair_mode: bool | None = None,
    game_speed: float | None = None,
    auto_rematch: bool | None = None,
    reset_match: bool = False,
) -> dict[str, Any]:
    """Switch game adapter ('sim_ra2', 'ra2_web', 'openra_tcp'), adjust match rules, or reset the match cleanly."""
    actions: list[str] = []
    result_mode: str | None = None
    result_rules: dict[str, Any] | None = None

    mode_clean = (adapter_mode or "").strip().lower()
    if mode_clean:
        if mode_clean not in VALID_ADAPTER_MODES:
            raise ValueError(
                f"Invalid adapter_mode {adapter_mode!r}. "
                f"Must be one of: {', '.join(sorted(VALID_ADAPTER_MODES))}"
            )
        mode_resp = await _api_request("POST", "/api/mode", json_body={"mode": mode_clean})
        result_mode = mode_resp.get("adapter_mode", mode_clean)
        actions.append(f"mode={result_mode}")

    rules_patch: dict[str, Any] = {}
    if fair_mode is not None:
        rules_patch["fair_mode"] = bool(fair_mode)
    if game_speed is not None:
        if not (0.25 <= float(game_speed) <= 4.0):
            raise ValueError("game_speed must be between 0.25 and 4.0")
        rules_patch["game_speed"] = float(game_speed)
    if auto_rematch is not None:
        rules_patch["auto_rematch"] = bool(auto_rematch)

    if rules_patch:
        rules_resp = await _api_request("POST", "/api/rules", json_body=rules_patch)
        result_rules = rules_resp.get("rules")
        actions.append("rules_updated")

    if reset_match:
        await _api_request("POST", "/api/match/reset")
        actions.append("match_reset")

    if result_mode is None or result_rules is None:
        state = await _api_request("GET", "/api/state")
        if result_mode is None:
            result_mode = state.get("adapter_mode", "sim_ra2")
        if result_rules is None:
            result_rules = (state.get("snapshot") or {}).get("rules") or {}

    return {
        "ok": True,
        "adapter_mode": result_mode,
        "rules": result_rules,
        "reset_performed": bool(reset_match),
        "actions": actions,
    }


@mcp.tool()
async def get_post_match_lessons() -> dict[str, Any]:
    """Retrieve accumulated cross-match lessons (GET /api/lessons) so external agents learn across rounds."""
    data = await _api_request("GET", "/api/lessons")
    lessons = data.get("lessons") or []
    wins = sum(1 for item in lessons if item.get("won"))
    avg_kd = (
        round(sum(float(item.get("kd_ratio", 0.0)) for item in lessons) / len(lessons), 2)
        if lessons
        else 0.0
    )
    return {
        "count": len(lessons),
        "wins": wins,
        "losses": len(lessons) - wins,
        "win_rate": round(wins / len(lessons), 3) if lessons else None,
        "avg_kd_ratio": avg_kd,
        "lessons": lessons,
    }


_SOVIET_RA2_GUIDE: dict[str, Any] = {
    "game": "Red Alert 2",
    "faction": "Soviet",
    "buildings": [
        {"code": "NACNST", "name": "Construction Yard", "cost": 2500, "prereq": "Deploy SMCV", "role": "Base core; unlocks structures"},
        {"code": "NAPOWR", "name": "Tesla Reactor", "cost": 600, "prereq": "NACNST", "role": "+100 Power (keep surplus >= +30)"},
        {"code": "NAREFN", "name": "Soviet Ore Refinery", "cost": 2000, "prereq": "NAPOWR", "role": "Includes free War Miner (HARV); core income"},
        {"code": "NAHAND", "name": "Soviet Barracks", "cost": 500, "prereq": "NAPOWR", "role": "Trains E2 Conscripts, Dogs, FLAKT"},
        {"code": "NAWEAP", "name": "Soviet War Factory", "cost": 2000, "prereq": "NAREFN", "role": "Core armor factory (HTNK/FLAK/V3/APOC)"},
        {"code": "NARADR", "name": "Radar Tower", "cost": 1000, "prereq": "NAREFN", "role": "Unlocks V3 Launcher & tech path"},
        {"code": "NADEPT", "name": "Service Depot", "cost": 800, "prereq": "NAWEAP", "role": "Repairs damaged armor & unlocks MCV"},
        {"code": "NATECH", "name": "Soviet Battle Lab", "cost": 2000, "prereq": "NAWEAP + NARADR", "role": "Unlocks Apocalypse Tank (APOC) & Kirov"},
        {"code": "TESLA", "name": "Tesla Coil", "cost": 1500, "prereq": "NARADR", "role": "Heavy anti-armor base defense (needs power)"},
    ],
    "units": [
        {"code": "HARV", "name": "War Miner", "cost": 1400, "prereq": "NAWEAP", "role": "Armored harvester; maintain 2 normal / 3 boom"},
        {"code": "E2", "name": "Conscript", "cost": 100, "prereq": "NAHAND", "role": "Cheap meatshield & garrison infantry"},
        {"code": "FLAKT", "name": "Flak Trooper", "cost": 300, "prereq": "NAHAND + NARADR", "role": "Budget anti-air infantry"},
        {"code": "FLAK", "name": "Flak Track", "cost": 500, "prereq": "NAWEAP", "role": "Fast mobile anti-air hard counter vs Rocketeers"},
        {"code": "HTNK", "name": "Rhino Tank", "cost": 900, "prereq": "NAWEAP", "role": "Backbone MBT (420 HP); crushes Allied Grizzlies early"},
        {"code": "V3", "name": "V3 Launcher", "cost": 800, "prereq": "NAWEAP + NARADR", "role": "Long-range siege artillery vs Prism Towers & bases"},
        {"code": "APOC", "name": "Apocalypse Tank", "cost": 1750, "prereq": "NAWEAP + NATECH", "role": "Apex heavy tank (800 HP, dual cannon + AA, self-heals)"},
        {"code": "ZEP", "name": "Kirov Airship", "cost": 2000, "prereq": "NAWEAP + NATECH", "role": "Heavy siege bomber if enemy lacks AA"},
    ],
    "pro_build_order": [
        "1. Deploy MCV immediately (never send MCV/SMCV into combat).",
        "2. Build NAPOWR (Tesla Reactor) -> NAHAND (Barracks) + scout infantry.",
        "3. Build NAREFN (Ore Refinery) -> NAWEAP (War Factory) immediately.",
        "4. Queue HTNK (Rhino Tanks) continuously + 2nd HARV; rally 4+ Rhinos before pushing.",
        "5. Build NARADR -> NATECH (Battle Lab) once income stabilizes; transition to APOC + V3/FLAK.",
        "6. Keep power_provided >= power_used + 30 at all times (low power slows build speed by 50%).",
    ],
    "hard_counters": {
        "vs_rocketeers_air": "Build FLAK (Flak Track) & FLAKT (Flak Trooper) when >=3 enemy air units appear; APOC also provides heavy AA.",
        "vs_prism_towers_turrets": "Switch tactic to focus_turrets + queue V3 Launchers (outrange Prism Towers) and tank damage with APOC.",
        "vs_allied_early_game": "Rhino Tank (HTNK) rush beats Grizzly Tanks (MTNK) 1-for-1; raid Chrono Miners (CMIN) with raid_economy before Allied Battle Lab finishes.",
        "vs_mirage_prism_tanks": "Concentrate fire (frontline_focus) with Rhinos/Apocalypse + Conscript screen; retreat <28% HP heavy armor.",
    },
}

_ALLIED_RA2_GUIDE: dict[str, Any] = {
    "game": "Red Alert 2",
    "faction": "Allied",
    "buildings": [
        {"code": "GACNST", "name": "Allied ConYard", "cost": 2500, "prereq": "Deploy AMCV", "role": "Base core"},
        {"code": "GAPOWR", "name": "Power Plant", "cost": 800, "prereq": "GACNST", "role": "+200 Power"},
        {"code": "GAREFN", "name": "Ore Refinery", "cost": 2000, "prereq": "GAPOWR", "role": "Includes free Chrono Miner (CMIN)"},
        {"code": "GAPILE", "name": "Allied Barracks", "cost": 500, "prereq": "GAPOWR", "role": "Trains E1 GI, Dogs, ROCK Rocketeers"},
        {"code": "GAWEAP", "name": "Allied War Factory", "cost": 2000, "prereq": "GAREFN", "role": "Builds MTNK, FV IFV, MIRG, SREF"},
        {"code": "GAAIRC", "name": "Airforce Command HQ", "cost": 1000, "prereq": "GAREFN", "role": "Radar + Harriers + tech bridge"},
        {"code": "GATECH", "name": "Allied Battle Lab", "cost": 2000, "prereq": "GAWEAP + GAAIRC", "role": "Unlocks Mirage Tank & Prism Tank"},
        {"code": "PRISM", "name": "Prism Tower (ATESLA)", "cost": 1500, "prereq": "GAAIRC", "role": "Chained high-burst laser defense"},
        {"code": "PATRIOT", "name": "Patriot Missile", "cost": 1000, "prereq": "GAAIRC", "role": "Long-range anti-air defense"},
    ],
    "units": [
        {"code": "CMIN", "name": "Chrono Miner", "cost": 1400, "prereq": "GAWEAP", "role": "Teleports ore back to refinery (vulnerable to raids)"},
        {"code": "E1", "name": "GI", "cost": 200, "prereq": "GAPILE", "role": "Deployable anti-infantry/light-armor sandbag defense"},
        {"code": "ROCK", "name": "Rocketeer (JUMPJET)", "cost": 600, "prereq": "GAPILE + GAAIRC", "role": "Fast airborne harassment & map control"},
        {"code": "MTNK", "name": "Grizzly Tank", "cost": 700, "prereq": "GAWEAP", "role": "Fast skirmish tank (340 HP); kite Rhinos, avoid head-on slugfests"},
        {"code": "FV", "name": "IFV", "cost": 600, "prereq": "GAWEAP", "role": "Fast anti-air / modular support vehicle"},
        {"code": "MIRG", "name": "Mirage Tank (MGTK)", "cost": 1000, "prereq": "GAWEAP + GATECH", "role": "Stealth tree-disguised anti-armor ambusher"},
        {"code": "SREF", "name": "Prism Tank", "cost": 1200, "prereq": "GAWEAP + GATECH", "role": "Glass-cannon siege beam; deletes bases & infantry"},
    ],
    "pro_build_order": [
        "1. Deploy AMCV -> GAPOWR -> GAPILE (scout Dogs + GIs) -> GAREFN -> GAWEAP.",
        "2. Build 2nd Chrono Miner + Grizzly Tanks (MTNK) to survive early Soviet Rhino pressure.",
        "3. Tech GAAIRC (harass with Rocketeers if enemy skips Flak) -> GATECH (Battle Lab).",
        "4. Mass Mirage Tanks (MIRG) to screen + Prism Tanks (SREF) to melt enemy base.",
    ],
    "hard_counters": {
        "vs_rhino_rush": "Hold with deployed GIs + Pillboxes + Grizzlies; never trade Grizzlies 1v1 open-field against Rhinos.",
        "vs_kirov_air": "Mass IFVs (FV) + Patriot Missiles + Rocketeers.",
        "vs_apocalypse_tanks": "Ambush with Mirage Tanks (MIRG) + kite with Prism Tanks (SREF) behind frontline screen.",
    },
}

_OPENRA_GUIDE: dict[str, Any] = {
    "game": "OpenRA (Red Alert 1 via openra_tcp)",
    "faction": "OpenRA RA1 (Soviet & Allied codes)",
    "buildings": [
        {"code": "fact", "name": "Construction Yard", "cost": 2000, "prereq": "Deploy mcv", "role": "Base core"},
        {"code": "powr", "name": "Power Plant", "cost": 300, "prereq": "fact", "role": "+100 Power"},
        {"code": "apwr", "name": "Adv. Power Plant", "cost": 500, "prereq": "dome", "role": "+200 Power"},
        {"code": "proc", "name": "Ore Refinery", "cost": 1400, "prereq": "powr", "role": "Economy core (+free harv)"},
        {"code": "barr", "name": "Soviet Barracks (tent=Allied)", "cost": 300, "prereq": "powr", "role": "Infantry production"},
        {"code": "weap", "name": "War Factory", "cost": 2000, "prereq": "proc", "role": "Armor & harvester production"},
        {"code": "dome", "name": "Radar Dome", "cost": 1000, "prereq": "proc", "role": "Minimap & tech bridge"},
        {"code": "fix", "name": "Service Depot", "cost": 1200, "prereq": "weap", "role": "Repairs armor & unlocks MCV"},
        {"code": "stek", "name": "Soviet Tech Center (atek=Allied)", "cost": 1500, "prereq": "weap + dome", "role": "Unlocks Mammoth Tank (4tnk) & superweapons"},
        {"code": "tsla", "name": "Tesla Coil", "cost": 1200, "prereq": "dome", "role": "Heavy defense tower"},
        {"code": "sam", "name": "SAM Site", "cost": 750, "prereq": "dome", "role": "Anti-air defense"},
    ],
    "units": [
        {"code": "harv", "name": "Ore Truck", "cost": 1100, "prereq": "weap", "role": "Harvester (maintain 2-3 per refinery)"},
        {"code": "3tnk", "name": "Heavy Tank", "cost": 1150, "prereq": "weap", "role": "Soviet mainline tank (maps from HTNK)"},
        {"code": "4tnk", "name": "Mammoth Tank", "cost": 2000, "prereq": "weap + stek", "role": "Apex heavy armor + AA missiles (maps from APOC)"},
        {"code": "ftrk", "name": "Flak Truck", "cost": 600, "prereq": "weap", "role": "Fast anti-air & anti-infantry (maps from FLAK)"},
        {"code": "v2rl", "name": "V2 Rocket Launcher", "cost": 900, "prereq": "weap + dome", "role": "Long-range siege artillery (maps from V3)"},
        {"code": "2tnk", "name": "Medium Tank", "cost": 850, "prereq": "weap", "role": "Allied mainline tank (maps from MTNK)"},
        {"code": "e1", "name": "Rifle Infantry", "cost": 100, "prereq": "barr/tent", "role": "Cheap anti-infantry"},
        {"code": "e3", "name": "Rocket Soldier", "cost": 300, "prereq": "barr/tent", "role": "Anti-armor & anti-air infantry"},
    ],
    "ra2_to_openra_mapping": {
        "NAPOWR": "powr",
        "NAREFN": "proc",
        "NAWEAP": "weap",
        "HARV": "harv",
        "HTNK": "3tnk",
        "APOC": "4tnk",
        "FLAK": "ftrk",
        "V3": "v2rl",
    },
    "pro_build_order": [
        "1. Deploy mcv -> powr -> proc -> barr (scout) -> weap.",
        "2. Queue 2nd harv + continuous 3tnk (Heavy Tanks) or 2tnk (Medium Tanks).",
        "3. Add 2nd proc + dome + ftrk (anti-air) -> stek -> 4tnk Mammoth Tanks & v2rl siege.",
    ],
    "hard_counters": {
        "vs_air_mig_hind_heli": "Flak Trucks (ftrk) + Rocket Soldiers (e3) + SAM Sites (sam).",
        "vs_tesla_turret_lines": "V2 Rocket Launchers (v2rl) + focus_turrets tactic.",
        "vs_allied_light_medium_tanks": "Soviet Heavy Tank (3tnk) mass + repair rotation at fix.",
    },
}

_UNIVERSAL_AGENT_RULES: dict[str, Any] = {
    "tactics": {
        "focus_turrets": "Prioritize enemy Prism Towers / Tesla Coils / Patriots; pairs with V3 or Apocalypse.",
        "raid_economy": "Hunt enemy Chrono Miners / Harvesters & Refineries; starves tech transition.",
        "all_out_attack": "Push straight into enemy ConYards & War Factories when army advantage is clear.",
        "frontline_focus": "Focus-fire nearest/lowest-HP enemy combat units to win armor trades.",
        "defend_base": "Pull all combat units back to intercept threats near your base.",
        "boom_economy": "Expand to 3 harvesters + 3 refineries while holding forward perimeter.",
    },
    "safety_rules": [
        "MCV / SMCV / AMCV and support units are strictly protected server-side (never include their IDs in order_units/retreat_units).",
        "Keep order batches <= 32 commands per issue_unit_orders call.",
        "Coordinates are normalized 0..100 across map_width/map_height.",
        "Always rally 4+ combat units before pushing out into fog-of-war.",
    ],
}


@mcp.tool()
async def get_unit_guide(faction: str = "soviet") -> dict[str, Any]:
    """Return a concise Red Alert 2 & OpenRA cheat sheet (unit codes, costs, prerequisites, pro build order, hard counters).

    Supported faction values: 'soviet' (default), 'allied', 'openra', 'all'.
    """
    key = (faction or "soviet").strip().lower()
    aliases = {
        "soviet": "soviet",
        "russia": "soviet",
        "ussr": "soviet",
        "ra2": "soviet",
        "allied": "allied",
        "allies": "allied",
        "usa": "allied",
        "openra": "openra",
        "ra1": "openra",
        "all": "all",
    }
    resolved = aliases.get(key)
    if resolved is None:
        raise ValueError(f"Unknown faction {faction!r}. Use one of: soviet, allied, openra, all")

    if resolved == "soviet":
        return {"guide": _SOVIET_RA2_GUIDE, "ai_carry_rules": _UNIVERSAL_AGENT_RULES}
    if resolved == "allied":
        return {"guide": _ALLIED_RA2_GUIDE, "ai_carry_rules": _UNIVERSAL_AGENT_RULES}
    if resolved == "openra":
        return {"guide": _OPENRA_GUIDE, "ai_carry_rules": _UNIVERSAL_AGENT_RULES}
    return {
        "guides": {
            "soviet": _SOVIET_RA2_GUIDE,
            "allied": _ALLIED_RA2_GUIDE,
            "openra": _OPENRA_GUIDE,
        },
        "ai_carry_rules": _UNIVERSAL_AGENT_RULES,
    }


def main() -> None:
    """Entry point for the ai-carry-mcp stdio MCP server."""
    global _base_url_override

    parser = argparse.ArgumentParser(description="AI Carry Universal MCP Server (stdio)")
    parser.add_argument(
        "--url",
        default=None,
        help=f"AI Carry HTTP base URL (overrides AI_CARRY_URL; default: {DEFAULT_AI_CARRY_URL})",
    )
    args = parser.parse_args()

    # Never log to stdout under MCP stdio transport
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    if args.url:
        _base_url_override = args.url.strip().rstrip("/")

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
