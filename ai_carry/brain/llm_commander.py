from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from ai_carry.config import Settings
from ai_carry.core.models import (
    CommanderDecision,
    GameSnapshot,
    SessionStats,
    TACTIC_LABELS,
    TacticId,
    VoteOptionState,
)

logger = logging.getLogger(__name__)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_VALID_THREATS = frozenset({"low", "medium", "high", "critical"})

SYSTEM_PROMPT = """You are AI Carry (AI 代打), a legendary Red Alert 2 Grandmaster tactician AND electric live Twitch/Esports shoutcaster running locally.
You steer the 10 Hz tactical engine by choosing ONE strategic tactic, a primary production unit focus, an honest win probability estimate, and HIGH-ENERGY broadcast play-by-play commentary (think GSL StarCraft / Red Alert World Finals — vivid, dramatic, witty, punchy, NEVER robotic!).

Allowed `tactic` values (exact strings):
- "focus_turrets" (1 优先拆塔 / Focus enemy Prism Towers & Patriots first)
- "raid_economy" (2 断敌经济 / Hunt enemy Chrono Miners & Refineries)
- "all_out_attack" (3 全军总攻 / Push straight into enemy ConYards & War Factories)
- "frontline_focus" (4 前线集火 / Concentrate fire on active frontline army)
- "defend_base" (稳守基地 / Pull forces to defend base)
- "boom_economy" (暴矿发育 / Expand refineries & harvesters before pushing)

Allowed `production_focus` values: "apocalypse", "rhino", "flak", "v3".
Allowed `threat_level` values: "low", "medium", "high", "critical".

Rules:
1. If the human commander gives an explicit directive, prioritize it immediately unless base survival requires defense.
2. Respect audience tactical vote leader when ties/close battles happen, and hype up the crowd's tactical call!
3. Counter heavy enemy Rocketeers (air) with "flak"; counter heavy Prism Towers with "v3" or "apocalypse".
4. Make `commentary_en` and `commentary_zh` sound like a live esports shoutcaster reacting to dramatic swings, tank clashes, Kirov drops, base sieges, and comebacks.
5. Output ONLY a single valid JSON object with keys:
   {"tactic": "...", "production_focus": "...", "win_prob": 55, "threat_level": "medium", "priority_target_zh": "<=14中文字符优先目标", "priority_target_en": "<=24 chars priority target", "commentary_zh": "<=28 Chinese chars hype esports callout", "commentary_en": "<=18 words electric English shoutcast callout", "reasoning_zh": "<=48 Chinese chars clear tactical rationale shown live to viewers", "reasoning_en": "<=26 words crisp tactical insight for Twitch viewers"}
"""


def estimate_win_prob(snap: GameSnapshot) -> tuple[int, str]:
    """Deterministic live battlefield advantage (0..100) and threat level."""
    if snap.match_over:
        won = any(p.is_self and p.alive for p in snap.players) and not any(
            not p.is_self and p.alive for p in snap.players
        )
        return (100, "low") if won else (0, "critical")

    enemies = [p for p in snap.players if not p.is_self]
    alive_enemies = sum(1 for p in enemies if p.alive)
    eliminated_enemies = max(0, len(enemies) - alive_enemies)

    score = 50.0
    score += eliminated_enemies * 11.0
    if alive_enemies >= 3:
        score -= 8.0
    elif alive_enemies == 1:
        score += 6.0

    own_power = snap.armor_count * 3.0 + len(snap.own_units) * 0.8 + len(snap.own_buildings) * 1.4
    vis_enemy_power = len(snap.visible_enemies) * 2.1 + len(snap.visible_enemy_buildings) * 1.1
    score += max(-22.0, min(26.0, (own_power - vis_enemy_power) * 0.9))

    kd_delta = snap.losses_enemy - snap.losses_own
    score += max(-16.0, min(20.0, kd_delta * 1.15))

    econ_bonus = min(8.0, (snap.cash / 2500.0) + snap.refineries * 1.2 + snap.harvesters * 0.9)
    score += econ_bonus - 3.5

    # Check immediate threat near own base
    near_threats = 0
    if snap.own_buildings and snap.visible_enemies:
        bx = sum(b.x for b in snap.own_buildings) / len(snap.own_buildings)
        by = sum(b.y for b in snap.own_buildings) / len(snap.own_buildings)
        for e in snap.visible_enemies:
            dx = e.x - bx
            dy = e.y - by
            if (dx * dx + dy * dy) <= 26.0 * 26.0:
                near_threats += 1

    if near_threats >= 5:
        score -= 14.0
    elif near_threats >= 3:
        score -= 7.0

    prob = max(8, min(95, int(round(score))))

    if near_threats >= 5 or prob <= 28:
        threat = "critical"
    elif near_threats >= 2 or prob <= 44 or len(snap.visible_enemies) >= 10:
        threat = "high"
    elif snap.engagement.active or len(snap.visible_enemies) >= 4:
        threat = "medium"
    else:
        threat = "low"
    return prob, threat


def parse_commander_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extract and parse JSON payload even if wrapped in <think> blocks or markdown fences."""
    if not raw_text:
        return None
    cleaned = _THINK_RE.sub("", raw_text).strip()
    m = _FENCE_RE.search(cleaned)
    if m:
        cleaned = m.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _coerce_tactic(val: Any, default: TacticId) -> TacticId:
    s = str(val or "").strip().lower()
    for t in TacticId:
        if s == t.value:
            return t
    return default


class LocalLLMCommander:
    """Slow-loop asynchronous local LLM strategist wired to ROG20 Basalt (DeepSeek-V4.1-Flash)."""

    def __init__(self, settings: Settings, client: Optional[httpx.AsyncClient] = None) -> None:
        self.settings = settings
        self._external_client = client
        self._lessons_path: Path = settings.data_dir / "lessons.json"
        self._stats_path: Path = settings.data_dir / "session_stats.json"
        self.lessons: List[Dict[str, Any]] = self._load_lessons()
        self.session_stats: SessionStats = self._load_session_stats()
        self._decision_seq: int = 0
        self.last_ok: bool = False
        self.last_error: str = ""

    def _load_lessons(self) -> List[Dict[str, Any]]:
        try:
            if self._lessons_path.exists():
                data = json.loads(self._lessons_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data[-12:]
        except Exception:
            pass
        return []

    def _load_session_stats(self) -> SessionStats:
        try:
            if self._stats_path.exists():
                data = json.loads(self._stats_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return SessionStats(**data)
        except Exception:
            pass
        return SessionStats()

    def _save_session_stats(self) -> None:
        try:
            self.settings.ensure_dirs()
            tmp = self._stats_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.session_stats.model_dump(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, self._stats_path)
        except OSError as exc:
            logger.warning("Failed to persist session stats to %s: %s", self._stats_path, exc)

    def record_match_lesson(self, snap: GameSnapshot, active_tactic: TacticId) -> Dict[str, Any]:
        won = any(p.is_self and p.alive for p in snap.players) and not any(
            not p.is_self and p.alive for p in snap.players
        )
        kd = round(snap.losses_enemy / max(1, snap.losses_own), 2)
        entry = {
            "match": snap.match_number,
            "map": snap.map_name,
            "won": won,
            "elapsed_s": snap.elapsed_s,
            "losses_own": snap.losses_own,
            "losses_enemy": snap.losses_enemy,
            "kd_ratio": kd,
            "closing_tactic": active_tactic.value,
            "note": (
                f"Match #{snap.match_number} {'WIN' if won else 'LOSS'} in {int(snap.elapsed_s)}s "
                f"(K/D {kd}, closing tactic={active_tactic.value})"
            ),
        }
        self.lessons.append(entry)
        self.lessons = self.lessons[-12:]

        # Update persistent broadcast scoreboard
        st = self.session_stats
        st.matches_played += 1
        st.total_kills += max(0, int(snap.losses_enemy))
        st.total_losses += max(0, int(snap.losses_own))
        if won:
            st.wins += 1
            st.win_streak += 1
            if st.win_streak > st.best_streak:
                st.best_streak = st.win_streak
            if snap.elapsed_s > 0 and (st.fastest_win_s is None or snap.elapsed_s < st.fastest_win_s):
                st.fastest_win_s = round(float(snap.elapsed_s), 1)
        else:
            st.losses += 1
            st.win_streak = 0
        self._save_session_stats()

        try:
            self.settings.ensure_dirs()
            tmp = self._lessons_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.lessons, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self._lessons_path)
        except OSError as exc:
            logger.warning("Failed to persist match lesson to %s: %s", self._lessons_path, exc)
        return entry

    def build_brief(
        self,
        snap: GameSnapshot,
        votes: List[VoteOptionState],
        user_directive: str,
        current_tactic: TacticId,
    ) -> str:
        alive_enemies = [f"{p.faction_en}({p.color_name_en})" for p in snap.players if not p.is_self and p.alive]
        dead_enemies = [f"{p.faction_en}" for p in snap.players if not p.is_self and not p.alive]
        enemy_air = sum(1 for u in snap.visible_enemies if u.category == "air")
        enemy_turrets = sum(1 for b in snap.visible_enemy_buildings if b.category == "defense")
        vote_summary = ", ".join(f"{v.key}:{v.tactic.value}={v.votes}" for v in votes)
        lesson_lines = "; ".join(x.get("note", "") for x in self.lessons[-3:]) or "None yet"
        est_prob, est_threat = estimate_win_prob(snap)

        return (
            f"Match #{snap.match_number} | Map: {snap.map_name} | Time: {int(snap.elapsed_s)}s\n"
            f"Telemetry Advantage Estimate: WinProb={est_prob}% | Threat={est_threat}\n"
            f"Economy: Cash=${snap.cash}, Power={snap.power_provided}/{snap.power_used}, "
            f"Refineries={snap.refineries}, Harvesters={snap.harvesters}\n"
            f"Own Army: Total={len(snap.own_units)}, Armor={snap.armor_count}, Losses={snap.losses_own}\n"
            f"Enemies Alive ({len(alive_enemies)}): {', '.join(alive_enemies) or 'None'} | "
            f"Eliminated: {', '.join(dead_enemies) or 'None'}\n"
            f"Visible Enemy Forces: Units={len(snap.visible_enemies)} (Air={enemy_air}), "
            f"Buildings={len(snap.visible_enemy_buildings)} (Turrets={enemy_turrets}), EnemyLosses={snap.losses_enemy}\n"
            f"Active Combat: {snap.engagement.matchup_en} | Target: {snap.engagement.target_en}\n"
            f"Current Tactic: {current_tactic.value}\n"
            f"Audience Votes: {vote_summary}\n"
            f"Human Commander Override: {user_directive or 'None'}\n"
            f"Recent Match Lessons: {lesson_lines}\n"
            f"Return JSON decision now."
        )

    def _fallback_decision(
        self,
        snap: GameSnapshot,
        current_tactic: TacticId,
        user_directive: str,
        reason: str,
    ) -> CommanderDecision:
        tactic = current_tactic
        prod = "apocalypse"
        ud = (user_directive or "").lower()
        if any(k in ud for k in ("发育", "补矿", "暴矿", "boom")):
            tactic = TacticId.BOOM_ECONOMY
            prod = "rhino"
        elif any(k in ud for k in ("拆塔", "光棱", "防御塔", "turret", "prism", "defense")):
            tactic = TacticId.FOCUS_TURRETS
            prod = "v3"
        elif any(k in ud for k in ("断敌", "断经济", "断矿", "切矿", "采矿车", "经济", "矿车", "矿场", "raid", "harvester", "econ")):
            tactic = TacticId.RAID_ECONOMY
            prod = "rhino"
        elif any(k in ud for k in ("总攻", "推平", "一波", "all out", "all-out", "rush", "push")):
            tactic = TacticId.ALL_OUT_ATTACK
            prod = "apocalypse"
        elif any(k in ud for k in ("集火", "前线", "frontline", "focus")):
            tactic = TacticId.FRONTLINE_FOCUS
            prod = "apocalypse"
        elif any(k in ud for k in ("守", "防守", "回防", "defend", "hold")):
            tactic = TacticId.DEFEND_BASE
            prod = "flak"
        elif sum(1 for u in snap.visible_enemies if u.category == "air") >= 4:
            prod = "flak"

        est_prob, est_threat = estimate_win_prob(snap)
        self._decision_seq += 1
        lbl = TACTIC_LABELS[tactic]
        target_zh = snap.engagement.target_zh or "前线敌军集群"
        target_en = snap.engagement.target_en or "Frontline Enemy Column"
        reason_zh = f"依据战况（装甲 {snap.armor_count} · 资金 ${snap.cash} · 胜率 {est_prob}%）维持【{lbl['zh']}】节奏。"
        return CommanderDecision(
            tactic=tactic,
            production_focus=prod,
            commentary_zh=f"执行【{lbl['zh']}】，装甲集群持续压制前线。",
            commentary_en=f"Executing {lbl['en']}; armored column pressing forward.",
            reasoning=reason,
            reasoning_zh=reason_zh,
            reasoning_en=reason[:180],
            win_prob=est_prob,
            threat_level=est_threat,  # type: ignore[arg-type]
            priority_target_zh=target_zh[:40],
            priority_target_en=target_en[:50],
            decision_id=self._decision_seq,
            source="fallback",
            model=self.settings.llm_model,
            latency_ms=0,
            timestamp=time.time(),
        )

    async def decide(
        self,
        snap: GameSnapshot,
        votes: List[VoteOptionState],
        user_directive: str,
        current_tactic: TacticId,
    ) -> CommanderDecision:
        if not self.settings.llm_enabled:
            return self._fallback_decision(snap, current_tactic, user_directive, "LLM disabled")

        brief = self.build_brief(snap, votes, user_directive, current_tactic)
        url = f"{self.settings.llm_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": brief},
            ],
            "temperature": 0.25,
            "max_tokens": 512,
        }

        t0 = time.perf_counter()
        try:
            if self._external_client is not None:
                resp = await self._external_client.post(url, json=payload, headers=headers, timeout=self.settings.llm_timeout_s)
            else:
                async with httpx.AsyncClient(timeout=self.settings.llm_timeout_s) as client:
                    resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
            content = body["choices"][0]["message"].get("content") or ""
            parsed = parse_commander_json(content)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if not parsed:
                self.last_ok = False
                self.last_error = "Non-JSON LLM response"
                return self._fallback_decision(snap, current_tactic, user_directive, "Unparseable LLM output")

            tactic = _coerce_tactic(parsed.get("tactic"), current_tactic)
            prod = str(parsed.get("production_focus") or "apocalypse").strip().lower()
            if prod not in {"apocalypse", "rhino", "flak", "v3"}:
                prod = "apocalypse"
            lbl = TACTIC_LABELS[tactic]
            comm_zh = str(parsed.get("commentary_zh") or f"切换【{lbl['zh']}】战术推进。").strip()[:80]
            comm_en = str(parsed.get("commentary_en") or f"Switching to {lbl['en']}.").strip()[:120]
            reasoning_en = str(parsed.get("reasoning_en") or parsed.get("reasoning") or "").strip()[:180]
            reasoning_zh = str(parsed.get("reasoning_zh") or "").strip()[:140]
            if not reasoning_zh:
                reasoning_zh = f"结合当前兵力（{snap.armor_count} 装甲）与战场态势，采用【{lbl['zh']}】压制对手。"
            reasoning = reasoning_en or reasoning_zh

            est_prob, est_threat = estimate_win_prob(snap)
            raw_prob = parsed.get("win_prob")
            if isinstance(raw_prob, (int, float)) and not isinstance(raw_prob, bool) and 0 <= raw_prob <= 100:
                blended_prob = int(round(0.6 * float(raw_prob) + 0.4 * float(est_prob)))
                win_prob = max(0, min(100, blended_prob))
            else:
                win_prob = est_prob

            raw_threat = str(parsed.get("threat_level") or est_threat).strip().lower()
            threat_level = raw_threat if raw_threat in _VALID_THREATS else est_threat

            target_zh = str(parsed.get("priority_target_zh") or snap.engagement.target_zh or "").strip()[:40]
            target_en = str(parsed.get("priority_target_en") or snap.engagement.target_en or "").strip()[:50]

            self._decision_seq += 1
            self.last_ok = True
            self.last_error = ""
            return CommanderDecision(
                tactic=tactic,
                production_focus=prod,
                commentary_zh=comm_zh,
                commentary_en=comm_en,
                reasoning=reasoning,
                reasoning_zh=reasoning_zh,
                reasoning_en=reasoning_en,
                win_prob=win_prob,
                threat_level=threat_level,  # type: ignore[arg-type]
                priority_target_zh=target_zh,
                priority_target_en=target_en,
                decision_id=self._decision_seq,
                source="deepseek",
                model=self.settings.llm_model,
                latency_ms=latency_ms,
                timestamp=time.time(),
            )
        except Exception as exc:
            self.last_ok = False
            self.last_error = str(exc)[:180]
            return self._fallback_decision(snap, current_tactic, user_directive, f"LLM fallback: {self.last_error}")
