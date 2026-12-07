from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

import httpx

from ai_carry.core.models import GameSnapshot, StreamAnalyticsState, TitleExperiment

logger = logging.getLogger(__name__)


class StreamAnalyticsTracker:
    """Tracks live Twitch viewers, chat engagement, 1v7 Gauntlet records, and A/B title experiments."""

    def __init__(
        self,
        data_dir: Path,
        get_channel: Callable[[], tuple[str, str]],
        get_snapshot: Callable[[], GameSnapshot],
        poll_interval_s: float = 60.0,
    ) -> None:
        self._data_dir = data_dir
        self._get_channel = get_channel
        self._get_snapshot = get_snapshot
        self._poll_interval_s = max(15.0, float(poll_interval_s))

        self._jsonl_path = data_dir / "stream_analytics.jsonl"
        self._state_path = data_dir / "analytics_state.json"

        self.live: bool = False
        self.platform: str = ""
        self.channel: str = ""
        self.current_viewers: int = 0
        self.peak_viewers: int = 0
        self.followers: int = 0
        self.uptime: str = ""
        self.stream_title: str = ""
        self.stream_game: str = ""
        self.last_poll_ts: float = 0.0

        # Gauntlet challenge records (e.g. 1v7 KO tracking)
        self.gauntlet_mode: str = "1v7"
        self.attempts: int = 1
        self.best_ko: int = 0
        self.best_total_enemies: int = 7
        self.gauntlet_wins: int = 0
        self.longest_survival_s: float = 0.0
        self._match_initial_enemies: Dict[int, int] = {}

        # Live chat / vote engagement tracking
        self._unique_chatters: Set[str] = set()
        self._chat_timestamps: Deque[float] = deque(maxlen=600)
        self._vote_timestamps: Deque[float] = deque(maxlen=600)
        self._viewer_samples: Deque[Dict[str, Any]] = deque(maxlen=120)
        self.experiments: List[TitleExperiment] = []

        self._task: Optional[asyncio.Task[Any]] = None
        self._running: bool = False
        self._load_state()

    def _load_state(self) -> None:
        try:
            if self._state_path.exists():
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.peak_viewers = int(raw.get("peak_viewers", 0))
                    self.attempts = max(1, int(raw.get("attempts", 1)))
                    self.best_ko = int(raw.get("best_ko", 0))
                    self.best_total_enemies = max(1, int(raw.get("best_total_enemies", 7)))
                    self.gauntlet_wins = int(raw.get("gauntlet_wins", 0))
                    self.longest_survival_s = float(raw.get("longest_survival_s", 0.0))
                    exps = raw.get("experiments")
                    if isinstance(exps, list):
                        self.experiments = [TitleExperiment(**e) for e in exps[-12:] if isinstance(e, dict)]
        except Exception as exc:
            logger.debug("Could not load analytics_state.json: %s", exc)

    def _save_state(self) -> None:
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "peak_viewers": self.peak_viewers,
                "attempts": self.attempts,
                "best_ko": self.best_ko,
                "best_total_enemies": self.best_total_enemies,
                "gauntlet_wins": self.gauntlet_wins,
                "longest_survival_s": round(self.longest_survival_s, 1),
                "experiments": [e.model_dump() for e in self.experiments[-12:]],
            }
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self._state_path)
        except OSError as exc:
            logger.debug("Failed saving analytics state: %s", exc)

    def _append_sample_jsonl(self, sample: Dict[str, Any]) -> None:
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            with self._jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(sample, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def record_chat(self, user: str, is_vote: bool = False) -> None:
        now = time.time()
        clean = str(user or "").strip().lower()
        if clean:
            self._unique_chatters.add(clean)
        self._chat_timestamps.append(now)
        if is_vote:
            self._vote_timestamps.append(now)
        if self.experiments:
            cur = self.experiments[-1]
            cur.chat_messages += 1
            if is_vote:
                cur.votes += 1

    def record_vote(self) -> None:
        now = time.time()
        self._vote_timestamps.append(now)
        if self.experiments:
            self.experiments[-1].votes += 1

    def _gauntlet_counts(self, snap: GameSnapshot) -> Tuple[int, int]:
        enemies = [p for p in snap.players if not p.is_self]
        alive_now = sum(1 for p in enemies if p.alive)
        explicit_ko = sum(1 for p in enemies if not p.alive)
        seen_total = len(enemies)
        mnum = max(0, int(getattr(snap, "match_number", 0) or 0))
        if mnum > 0 and seen_total > 0:
            prev_init = self._match_initial_enemies.get(mnum, 0)
            if seen_total > prev_init:
                self._match_initial_enemies[mnum] = seen_total
            # Keep map bounded on long 24/7 runs
            if len(self._match_initial_enemies) > 32:
                for old_k in sorted(self._match_initial_enemies.keys())[:-16]:
                    self._match_initial_enemies.pop(old_k, None)
        initial_total = self._match_initial_enemies.get(mnum, seen_total)
        total_enemies = max(seen_total, initial_total)
        ko_count = max(explicit_ko, max(0, total_enemies - alive_now)) if total_enemies > 0 else 0
        return total_enemies, ko_count

    def update_gauntlet_from_snapshot(self, snap: GameSnapshot, match_ended: bool = False, won: bool = False) -> None:
        total_enemies, ko_count = self._gauntlet_counts(snap)
        if total_enemies >= 5:
            self.gauntlet_mode = f"1v{total_enemies}"
            self.best_total_enemies = max(self.best_total_enemies, total_enemies)
        changed = False
        if ko_count > self.best_ko:
            self.best_ko = ko_count
            changed = True
        if snap.elapsed_s > self.longest_survival_s:
            self.longest_survival_s = round(float(snap.elapsed_s), 1)
            changed = True
        if match_ended:
            self.attempts += 1
            if won and total_enemies >= 5:
                self.gauntlet_wins += 1
            changed = True
        if changed:
            self._save_state()

    def register_experiment(self, title: str, variant: str = "A", note: str = "") -> TitleExperiment:
        clean_title = str(title or "").strip()[:140]
        if not clean_title:
            raise ValueError("Experiment title cannot be empty")
        now = time.time()
        if self.experiments and self.experiments[-1].ended_at is None:
            self.experiments[-1].ended_at = now
        exp = TitleExperiment(
            variant=str(variant or "A").strip()[:16],
            title=clean_title,
            note=str(note or "").strip()[:160],
            started_at=now,
            start_followers=self.followers,
            peak_viewers=self.current_viewers,
        )
        self.experiments.append(exp)
        self.experiments = self.experiments[-12:]
        self._save_state()
        return exp

    def _recent_rate_per_min(self, stamps: Deque[float], window_s: float = 300.0) -> float:
        cutoff = time.time() - window_s
        cnt = sum(1 for ts in stamps if ts >= cutoff)
        return round(cnt / (window_s / 60.0), 2)

    async def poll_once(self) -> Dict[str, Any]:
        plat, ch = self._get_channel()
        self.platform = plat
        self.channel = ch
        if plat != "twitch" or not ch:
            return self.export_state().model_dump()

        base = "https://decapi.me/twitch"
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                vc_r, fc_r, up_r, ti_r, gm_r = await asyncio.gather(
                    client.get(f"{base}/viewercount/{ch}"),
                    client.get(f"{base}/followcount/{ch}"),
                    client.get(f"{base}/uptime/{ch}"),
                    client.get(f"{base}/title/{ch}"),
                    client.get(f"{base}/game/{ch}"),
                    return_exceptions=True,
                )

            def _text(r: Any) -> str:
                if isinstance(r, httpx.Response) and r.status_code == 200:
                    return r.text.strip()
                return ""

            vc_txt = _text(vc_r)
            fc_txt = _text(fc_r)
            up_txt = _text(up_r)
            ti_txt = _text(ti_r)
            gm_txt = _text(gm_r)

            is_live = bool(vc_txt.isdigit())
            viewers = int(vc_txt) if vc_txt.isdigit() else 0
            followers = int(fc_txt) if fc_txt.isdigit() else self.followers

            self.live = is_live
            self.current_viewers = viewers
            if viewers > self.peak_viewers:
                self.peak_viewers = viewers
            self.followers = followers
            self.uptime = "" if "offline" in up_txt.lower() else up_txt[:60]
            if ti_txt and "not found" not in ti_txt.lower():
                active_title = self.experiments[-1].title if self.experiments else ""
                if self.stream_title and ti_txt != self.stream_title and ti_txt != active_title:
                    self.register_experiment(ti_txt, variant=f"V{len(self.experiments) + 1}", note="Auto-detected title change")
                elif not self.experiments:
                    self.register_experiment(ti_txt, variant="V1", note="Initial live title")
                self.stream_title = ti_txt[:140]
            if gm_txt and "not found" not in gm_txt.lower():
                self.stream_game = gm_txt[:80]
            self.last_poll_ts = time.time()

            # Update active experiment rolling averages
            if self.experiments:
                cur = self.experiments[-1]
                cur.samples += 1
                cur.avg_viewers = round(
                    ((cur.avg_viewers * (cur.samples - 1)) + viewers) / max(1, cur.samples),
                    2,
                )
                if viewers > cur.peak_viewers:
                    cur.peak_viewers = viewers
                cur.follows_gained = max(0, followers - cur.start_followers)

            snap = self._get_snapshot()
            sample_total, sample_ko = self._gauntlet_counts(snap)
            sample = {
                "ts": round(self.last_poll_ts, 1),
                "platform": plat,
                "channel": ch,
                "live": is_live,
                "viewers": viewers,
                "followers": followers,
                "title": self.stream_title,
                "match": snap.match_number,
                "enemies_total": sample_total,
                "enemies_ko": sample_ko,
                "chat_per_min": self._recent_rate_per_min(self._chat_timestamps),
                "votes_per_min": self._recent_rate_per_min(self._vote_timestamps),
            }
            self._viewer_samples.append(sample)
            self._append_sample_jsonl(sample)
            self._save_state()
        except Exception as exc:
            logger.debug("Twitch analytics poll failed: %s", exc)
        return self.export_state().model_dump()

    def export_state(self) -> StreamAnalyticsState:
        snap = self._get_snapshot()
        total_now, ko_now = self._gauntlet_counts(snap)
        total_now = total_now or self.best_total_enemies
        engagement = round(
            (len(self._unique_chatters) / max(1, max(self.current_viewers, self.peak_viewers))) * 100.0,
            1,
        )
        return StreamAnalyticsState(
            live=self.live,
            platform=self.platform,
            channel=self.channel,
            current_viewers=self.current_viewers,
            peak_viewers=self.peak_viewers,
            followers=self.followers,
            uptime=self.uptime,
            stream_title=self.stream_title,
            stream_game=self.stream_game,
            unique_chatters=len(self._unique_chatters),
            chat_per_min=self._recent_rate_per_min(self._chat_timestamps),
            votes_per_min=self._recent_rate_per_min(self._vote_timestamps),
            engagement_pct=min(100.0, engagement),
            gauntlet_mode=f"1v{total_now}" if total_now >= 2 else self.gauntlet_mode,
            attempts=self.attempts,
            current_ko=ko_now,
            total_enemies=total_now,
            best_ko=max(self.best_ko, ko_now),
            gauntlet_wins=self.gauntlet_wins,
            longest_survival_s=self.longest_survival_s,
            recent_samples=list(self._viewer_samples)[-30:],
            experiments=list(self.experiments)[-8:],
            last_poll_ts=self.last_poll_ts,
        )

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._poll_worker(), name="ai-carry-analytics-poll")

    async def stop(self) -> None:
        self._running = False
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _poll_worker(self) -> None:
        await asyncio.sleep(4.0)
        while self._running:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(self._poll_interval_s)
