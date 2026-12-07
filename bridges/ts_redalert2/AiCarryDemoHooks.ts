import { AiCarryOverlay, AiCarryIntent, AiCarryLiveConfig } from './AiCarryOverlay';

/**
 * Centralized AI Carry Demo & Live Control Hooks for ts-redalert2.
 *
 * Manages:
 *  - Query parameter configuration (?aicarry_demo=1, ?aicarry_speed=5, ?aicarry_nofog=1,
 *    ?aicarry_cursor=1, ?aicarry_autocam=1, ?aicarry_round=1, ?aicarry_rematch=1)
 *  - Display-only Viewer No-Fog-of-War (WorldView + Minimap shroud override; never mutates MapShroudTrait)
 *  - Real 1x–12x Game Speed (5x = 75 ticks/sec default in demo mode, toggleable live!)
 *  - Virtual AI Cursor + Intention Overlay + Esports Combat-Hotspot Auto-Director camera pan
 *  - 24/7 Auto-Rematch countdown & rotating small non-island land maps across rounds
 *  - Strict-origin postMessage listener from War Room (http://127.0.0.1:8790 / http://localhost:8790)
 */

export interface AiCarryDemoConfig {
    demo: boolean;
    pilot: boolean;
    speed?: number;
    noFog: boolean;
    cursor: boolean;
    autoCam: boolean;
    round: number;
    autoRematch: boolean;
    lang: 'zh' | 'en';
}

let activeRematchPending = false;

export function isAiCarryRematchPending(): boolean {
    return activeRematchPending;
}

const ALLOWED_WARROOM_ORIGINS = new Set<string>([
    'http://127.0.0.1:8790',
    'http://localhost:8790',
    'http://127.0.0.1:4000',
    'http://localhost:4000',
]);

const PREFERRED_GAUNTLET_8P_LAND_MAPS = [
    'heck',    // Heck Freezes Over (2-8) — legendary RA2 1v7 flat land arena!
    'mp25s8',  // Official 8p snow land meatgrinder
    'mp16u8',  // Official 8p urban land brawl
    'mp19t8',  // Official 8p temperate land brawl
    'mp15s8',  // Official 8p snow land arena
    'mp07t8',  // Official 8p temperate land arena
    'mp13t8',  // Official 8p temperate land arena
    'mp20t8',  // Official 8p temperate land arena
    'mp24t8',  // Official 8p land arena
    'mp32t8',  // Official 8p land arena
];

const PREFERRED_SMALL_LAND_MAPS = [
    'mp09t3', // Montana DMZ (compact 3p land meatgrinder)
    'mp03t4', // Country Swing 4p land
    'mp05t4', // Compact 4p land
    'mp18s3', // Compact 3p snow land brawl
    'mp06t2', // Compact 2p land brawl
    'mp02t2', // Compact 2p land brawl
    'littlbig',
    'country',
    'heck',
];

function parseBoolParam(params: URLSearchParams, keys: string[], defaultValue: boolean): boolean {
    for (const key of keys) {
        const raw = params.get(key);
        if (raw === null) continue;
        const low = raw.trim().toLowerCase();
        if (low === '0' || low === 'false' || low === 'no' || low === 'off') return false;
        if (low === '1' || low === 'true' || low === 'yes' || low === 'on') return true;
    }
    return defaultValue;
}

export function clampAiCarrySpeed(raw: unknown): number | undefined {
    const num = Number(raw);
    if (!Number.isFinite(num) || num <= 0) return undefined;
    return Math.max(1, Math.min(12, Math.round(num * 10) / 10));
}

export function getAiCarryDemoConfig(): AiCarryDemoConfig {
    if (typeof window === 'undefined' || !window.location?.search) {
        return {
            demo: false,
            pilot: false,
            speed: undefined,
            noFog: false,
            cursor: false,
            autoCam: false,
            round: 1,
            autoRematch: false,
            lang: 'zh',
        };
    }
    try {
        const params = new URLSearchParams(window.location.search);
        const demo = parseBoolParam(params, ['aicarry_demo'], false);
        const pilot = demo || parseBoolParam(params, ['aicarry_pilot'], false);
        const rawSpeed = params.get('aicarry_speed') ?? params.get('speed');
        const speed = rawSpeed !== null ? clampAiCarrySpeed(rawSpeed) : demo ? 3 : undefined;
        const noFog = parseBoolParam(params, ['aicarry_nofog', 'no_fog', 'nofog'], demo || pilot);
        const cursor = parseBoolParam(params, ['aicarry_cursor', 'cursor'], demo || pilot);
        const autoCam = parseBoolParam(params, ['aicarry_autocam', 'auto_cam', 'autocam'], demo || pilot);
        const rawRound = parseInt(params.get('aicarry_round') ?? '1', 10);
        const round = Number.isFinite(rawRound) && rawRound >= 1 ? rawRound : 1;
        const autoRematch = parseBoolParam(params, ['aicarry_rematch', 'auto_rematch', 'rematch'], demo);
        const langRaw = (params.get('lang') ?? 'zh').trim().toLowerCase();
        const lang: 'zh' | 'en' = langRaw === 'en' ? 'en' : 'zh';
        return { demo, pilot, speed, noFog, cursor, autoCam, round, autoRematch, lang };
    } catch {
        return {
            demo: false,
            pilot: false,
            speed: undefined,
            noFog: false,
            cursor: false,
            autoCam: false,
            round: 1,
            autoRematch: false,
            lang: 'zh',
        };
    }
}

export function getAiCarryRound(): number {
    return getAiCarryDemoConfig().round;
}

export function isAiCarryDemoMode(): boolean {
    return getAiCarryDemoConfig().demo;
}

export function shouldPilotHumanSeat(): boolean {
    return getAiCarryDemoConfig().pilot;
}

export function getInitialViewerNoFog(): boolean {
    return getAiCarryDemoConfig().noFog;
}

export function getInitialSpeedMultiplier(): number | undefined {
    return getAiCarryDemoConfig().speed;
}

export function isAllowedWarRoomOrigin(origin: string): boolean {
    if (!origin) return false;
    const normalized = origin.trim().replace(/\/+$/, '').toLowerCase();
    if (ALLOWED_WARROOM_ORIGINS.has(normalized)) return true;
    if (typeof window !== 'undefined' && window.location?.origin) {
        return normalized === window.location.origin.toLowerCase();
    }
    return false;
}

/**
 * Pick the purest Soviet Red hex color from PregameController's availablePlayerColors.
 */
export function pickSovietRedColor(availableColors: string[] | undefined): string | undefined {
    if (!Array.isArray(availableColors) || availableColors.length === 0) return undefined;
    let bestColor: string | undefined;
    let bestScore = -9999;

    for (const hex of availableColors) {
        const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || '').trim());
        if (!m) continue;
        const val = parseInt(m[1], 16);
        const r = (val >> 16) & 0xff;
        const g = (val >> 8) & 0xff;
        const b = val & 0xff;
        // Pure red maximizes r - max(g, b) with high red luminance
        const redness = r - Math.max(g, b) + r * 0.15;
        if (r >= 160 && redness > bestScore) {
            bestScore = redness;
            bestColor = hex;
        }
    }
    return bestColor;
}

function estimateMapAreaFromRawText(rawText: string): number {
    const localMatch = /LocalSize\s*=\s*\d+\s*,\s*\d+\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(rawText);
    if (localMatch) {
        const w = Number(localMatch[1]);
        const h = Number(localMatch[2]);
        if (w > 0 && h > 0) return w * h;
    }
    const sizeMatch = /Size\s*=\s*\d+\s*,\s*\d+\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(rawText);
    if (sizeMatch) {
        const w = Number(sizeMatch[1]);
        const h = Number(sizeMatch[2]);
        if (w > 0 && h > 0) return w * h;
    }
    return Number.POSITIVE_INFINITY;
}

/**
 * Select a compact non-island 2–4p land map, rotating across the top 4 smallest land maps
 * by `(round - 1) % topMaps.length` so every round plays on a fresh tight land arena!
 */
export async function selectSmallDemoLandMap(
    mapList: any,
    mapFileLoader: any,
    preferredModeFilter?: string,
    round: number = getAiCarryRound(),
): Promise<{ entry: any; loaded: any; area: number } | undefined> {
    const allMaps: any[] = mapList?.getAll?.() ?? [];
    if (allMaps.length === 0) return undefined;

    const isNavalOrIsland = (m: any): boolean => {
        const name = String(m?.fileName || '').toLowerCase();
        if (/island|isle|bay|sea|ocean|canal|atoll|archipelago|pacific|caribbean|bermuda|mp01|mp10|mp21|mp23|mp31/i.test(name)) {
            return true;
        }
        const modes: any[] = Array.isArray(m?.gameModes) ? m.gameModes : [];
        if (modes.some((gm) => String(gm?.mapFilter || '').toLowerCase() === 'navalwar')) {
            return true;
        }
        return false;
    };

    const supportsMode = (m: any): boolean => {
        if (!preferredModeFilter) return true;
        const modes: any[] = Array.isArray(m?.gameModes) ? m.gameModes : [];
        if (modes.length === 0) return true;
        return modes.some((gm) => String(gm?.mapFilter || '').toLowerCase() === preferredModeFilter.toLowerCase());
    };

    // Prioritize 8-player (1v7 Gauntlet!) and 6-player non-island land maps FIRST for viral multi-faction spectacles!
    const gauntlet8p = allMaps.filter(
        (m) => m && m.maxSlots >= 8 && !isNavalOrIsland(m) && supportsMode(m),
    );
    const gauntlet6p = allMaps.filter(
        (m) => m && m.maxSlots >= 6 && !isNavalOrIsland(m) && supportsMode(m),
    );
    const landCandidates = allMaps.filter(
        (m) => m && m.maxSlots >= 3 && m.maxSlots <= 8 && !isNavalOrIsland(m) && supportsMode(m),
    );
    const pool =
        gauntlet8p.length > 0
            ? gauntlet8p
            : gauntlet6p.length > 0
              ? gauntlet6p
              : landCandidates.length > 0
                ? landCandidates
                : allMaps.filter((m) => m && m.maxSlots >= 2 && m.maxSlots <= 8);
    if (pool.length === 0) return undefined;

    const preferredPrefixes = gauntlet8p.length > 0 ? PREFERRED_GAUNTLET_8P_LAND_MAPS : PREFERRED_SMALL_LAND_MAPS;
    const ranked: any[] = [];
    const seen = new Set<string>();
    for (const prefix of preferredPrefixes) {
        const hit = pool.find((m) => String(m.fileName || '').toLowerCase().includes(prefix));
        if (hit && !seen.has(hit.fileName)) {
            seen.add(hit.fileName);
            ranked.push(hit);
        }
    }
    for (const m of pool) {
        if (ranked.length >= 16) break;
        if (!seen.has(m.fileName)) {
            seen.add(m.fileName);
            ranked.push(m);
        }
    }

    const evaluated: Array<{ entry: any; loaded: any; area: number; score: number }> = [];
    for (const candidate of ranked) {
        try {
            const loaded = await mapFileLoader.load(candidate.fileName);
            const rawText = typeof loaded?.readAsString === 'function' ? loaded.readAsString() : '';
            const area = estimateMapAreaFromRawText(rawText);
            // Strongly reward 8-player (1v7 Gauntlet!) maps while still preferring tighter arenas for constant action
            const slotFactor = candidate.maxSlots >= 8 ? 0.35 : candidate.maxSlots >= 6 ? 0.45 : candidate.maxSlots === 4 ? 0.62 : 1.0;
            const score = (Number.isFinite(area) ? area : 999999) * slotFactor;
            evaluated.push({ entry: candidate, loaded, area, score });
        } catch {
            // Skip unreadable map entry
        }
    }

    if (evaluated.length > 0) {
        evaluated.sort((a, b) => a.score - b.score);
        const topMaps = evaluated.slice(0, Math.min(4, evaluated.length));
        const safeRound = Number.isFinite(round) && round >= 1 ? Math.floor(round) : 1;
        const pickIdx = (safeRound - 1) % topMaps.length;
        const chosen = topMaps[pickIdx];
        console.info(
            `[AI Carry Demo] Round #${safeRound}: selected compact land map #${pickIdx + 1}/${topMaps.length} "${chosen.entry.fileName}" (maxSlots=${chosen.entry.maxSlots}, area=${chosen.area})`,
        );
        return { entry: chosen.entry, loaded: chosen.loaded, area: chosen.area };
    }
    return undefined;
}

export interface AiCarrySessionBindings {
    game: any;
    localPlayer: any;
    worldView: any;
    worldScene: any;
    minimap: any;
    renderer: any;
    hud?: any;
    uiScene?: any;
    sidebarModel?: any;
    playerUi?: any;
    isSinglePlayer: boolean;
}

export function attachAiCarryGameSession(bindings: AiCarrySessionBindings): { dispose(): void } {
    const cfg = getAiCarryDemoConfig();
    const shouldMountOverlay = cfg.demo || cfg.pilot || cfg.cursor || cfg.noFog || cfg.speed !== undefined;

    let currentNoFog = cfg.noFog;
    let currentLang: 'zh' | 'en' = cfg.lang;
    let autoRematchEnabled = cfg.autoRematch;
    let overlay: AiCarryOverlay | undefined;
    let disposed = false;
    let gameEndedHandled = false;
    let rematchCountdownInterval: number | undefined;
    let rematchNavigateTimeout: number | undefined;
    let rematchBannerEl: HTMLDivElement | undefined;
    let rematchTitleEl: HTMLDivElement | undefined;
    let rematchSubEl: HTMLDivElement | undefined;
    let rematchRemainingSec = 5;
    let rematchVictory = true;

    activeRematchPending = false;

    const clearRematchSchedule = () => {
        if (rematchCountdownInterval !== undefined) {
            window.clearInterval(rematchCountdownInterval);
            rematchCountdownInterval = undefined;
        }
        if (rematchNavigateTimeout !== undefined) {
            window.clearTimeout(rematchNavigateTimeout);
            rematchNavigateTimeout = undefined;
        }
        rematchBannerEl?.remove();
        rematchBannerEl = undefined;
        rematchTitleEl = undefined;
        rematchSubEl = undefined;
        activeRematchPending = false;
    };

    const updateRematchBannerText = () => {
        if (!rematchTitleEl || !rematchSubEl) return;
        const round = cfg.round;
        const nextRound = round + 1;
        const sec = Math.max(0, rematchRemainingSec);
        if (currentLang === 'en') {
            rematchTitleEl.textContent = rematchVictory
                ? `🏆 Match #${round} Victory! Next round (#${nextRound}) in ${sec}s...`
                : `⚔️ Match #${round} Defeat! Next round (#${nextRound}) in ${sec}s...`;
            rematchSubEl.textContent = `DeepSeek saving cross-match lesson · Rotating to Round #${nextRound} arena`;
        } else {
            rematchTitleEl.textContent = rematchVictory
                ? `🏆 第 ${round} 局苏俄大胜！${sec} 秒后自动开启第 ${nextRound} 局...`
                : `⚔️ 第 ${round} 局战败复盘！${sec} 秒后自动开启第 ${nextRound} 局...`;
            rematchSubEl.textContent = `DeepSeek 正在提炼跨局经验 · 第 ${nextRound} 局将自动轮换新战场`;
        }
    };

    const mountRematchBanner = (isVictory: boolean) => {
        if (typeof document === 'undefined' || !document.body) return;
        document.getElementById('aicarry-rematch-banner')?.remove();

        rematchVictory = isVictory;
        rematchRemainingSec = 5;

        const banner = document.createElement('div');
        banner.id = 'aicarry-rematch-banner';
        Object.assign(banner.style, {
            position: 'fixed',
            top: '22%',
            left: '50%',
            transform: 'translateX(-50%)',
            zIndex: '10001',
            pointerEvents: 'none',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: '8px',
            padding: '18px 30px',
            borderRadius: '16px',
            background: isVictory
                ? 'linear-gradient(135deg, rgba(127, 29, 29, 0.94), rgba(15, 23, 42, 0.95))'
                : 'linear-gradient(135deg, rgba(30, 41, 59, 0.95), rgba(15, 23, 42, 0.96))',
            border: isVictory
                ? '2px solid rgba(250, 204, 21, 0.92)'
                : '2px solid rgba(56, 189, 248, 0.85)',
            boxShadow: isVictory
                ? '0 14px 48px rgba(0, 0, 0, 0.78), 0 0 32px rgba(239, 68, 68, 0.55)'
                : '0 14px 48px rgba(0, 0, 0, 0.78), 0 0 28px rgba(56, 189, 248, 0.4)',
            color: '#fefce8',
            fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif',
            textAlign: 'center',
            maxWidth: '90vw',
            backdropFilter: 'blur(8px)',
        });

        const titleEl = document.createElement('div');
        Object.assign(titleEl.style, {
            fontSize: '21px',
            fontWeight: '900',
            letterSpacing: '0.03em',
            color: isVictory ? '#fde047' : '#e0f2fe',
            textShadow: '0 2px 10px rgba(0, 0, 0, 0.85)',
        });

        const subEl = document.createElement('div');
        Object.assign(subEl.style, {
            fontSize: '13px',
            fontWeight: '600',
            color: '#e2e8f0',
            letterSpacing: '0.02em',
        });

        banner.appendChild(titleEl);
        banner.appendChild(subEl);
        document.body.appendChild(banner);

        rematchBannerEl = banner;
        rematchTitleEl = titleEl;
        rematchSubEl = subEl;
        updateRematchBannerText();
    };

    const notifyBotMatchOver = (isVictory: boolean) => {
        let notified = false;
        try {
            const botsMap = bindings.game?.botManager?.bots;
            if (botsMap && typeof botsMap.values === 'function') {
                for (const bot of botsMap.values()) {
                    if (typeof bot?.pushMatchOverSnapshot === 'function') {
                        bot.pushMatchOverSnapshot(isVictory, cfg.round);
                        notified = true;
                    }
                }
            }
        } catch {
            // Safe ignore
        }
        if (!notified && typeof window !== 'undefined') {
            try {
                const activeBot = (window as any).__aiCarryActiveBot;
                if (typeof activeBot?.pushMatchOverSnapshot === 'function') {
                    activeBot.pushMatchOverSnapshot(isVictory, cfg.round);
                }
            } catch {
                // Safe ignore
            }
        }
    };

    const onGameEnded = () => {
        if (disposed || gameEndedHandled) return;
        gameEndedHandled = true;

        const lp = bindings.localPlayer;
        const isVictory = Boolean(
            lp &&
                (!lp.defeated ||
                    bindings.game?.alliances?.getAllies?.(lp)?.some?.((ally: any) => !ally.defeated)),
        );

        // Immediately push match_over: true snapshot so DeepSeek saves its cross-match lesson
        notifyBotMatchOver(isVictory);

        if (!cfg.demo || !autoRematchEnabled || typeof window === 'undefined') {
            return;
        }

        const nextRound = cfg.round + 1;
        activeRematchPending = true;
        mountRematchBanner(isVictory);

        rematchCountdownInterval = window.setInterval(() => {
            if (disposed || !autoRematchEnabled) {
                clearRematchSchedule();
                return;
            }
            rematchRemainingSec = Math.max(0, rematchRemainingSec - 1);
            updateRematchBannerText();
        }, 1000);

        rematchNavigateTimeout = window.setTimeout(() => {
            if (disposed || !autoRematchEnabled) {
                clearRematchSchedule();
                return;
            }
            try {
                const nextUrl = new URL(window.location.href);
                nextUrl.searchParams.set('aicarry_round', String(nextRound));
                nextUrl.searchParams.set('t', String(Date.now()));
                window.location.href = nextUrl.toString();
            } catch {
                // Safe ignore
            }
        }, 5000);
    };

    const applySpeed = (rawSpeed: unknown) => {
        if (!bindings.isSinglePlayer || !bindings.game?.desiredSpeed) return;
        const speed = clampAiCarrySpeed(rawSpeed);
        if (speed === undefined) return;
        // Update desiredSpeed so SoloPlayTurnManager recalculates turnMillis on next tick
        if (bindings.game.desiredSpeed.value === speed) {
            bindings.game.speed.value = speed;
        }
        bindings.game.desiredSpeed.value = speed;
        console.info(`[AI Carry] Game speed set to ${speed}x (${Math.round(speed * 15)} ticks/sec)`);
    };

    const applyNoFog = (enabled: boolean) => {
        if (!bindings.isSinglePlayer) return;
        currentNoFog = Boolean(enabled);
        try {
            // Display-only viewer No-Fog (WorldView + Minimap shroud override).
            // Never mutates MapShroudTrait so AI Carry remains 100% fog-safe and replays stay deterministic.
            bindings.worldView?.setViewerNoFog?.(currentNoFog);
            bindings.minimap?.setShroudOverride?.(currentNoFog);
        } catch (err) {
            console.warn('[AI Carry] Failed to toggle viewer no-fog:', err);
        }
    };

    // Apply initial speed & display-only viewer no-fog immediately
    if (cfg.speed !== undefined) {
        applySpeed(cfg.speed);
    }
    if (cfg.noFog) {
        applyNoFog(true);
    }

    // Subscribe to game end for final War Room snapshot + 24/7 auto-rematch loop
    bindings.game?.onEnd?.subscribe?.(onGameEnded);

    // Mount Virtual AI Cursor + Live Intention Overlay + Esports Combat-Hotspot Auto-Director
    if (shouldMountOverlay && bindings.worldScene) {
        overlay = new AiCarryOverlay({
            game: bindings.game,
            localPlayer: bindings.localPlayer,
            worldScene: bindings.worldScene,
            renderer: bindings.renderer,
            hud: bindings.hud,
            uiScene: bindings.uiScene,
            sidebarModel: bindings.sidebarModel,
            playerUi: bindings.playerUi,
            cursorEnabled: cfg.cursor,
            autoCamEnabled: cfg.autoCam,
            lang: cfg.lang,
        });
    }

    const applyLiveConfig = (raw: Record<string, unknown>) => {
        if (!raw || typeof raw !== 'object') return;
        const rawRematch =
            typeof raw.autoRematch === 'boolean'
                ? raw.autoRematch
                : typeof raw.auto_rematch === 'boolean'
                  ? raw.auto_rematch
                  : typeof raw.rematch === 'boolean'
                    ? raw.rematch
                    : typeof raw.aicarry_rematch === 'boolean'
                      ? raw.aicarry_rematch
                      : undefined;

        const live: AiCarryLiveConfig = {
            speed: raw.speed !== undefined ? clampAiCarrySpeed(raw.speed) : undefined,
            noFog:
                typeof raw.noFog === 'boolean'
                    ? raw.noFog
                    : typeof raw.no_fog === 'boolean'
                      ? raw.no_fog
                      : undefined,
            cursor:
                typeof raw.cursor === 'boolean'
                    ? raw.cursor
                    : typeof raw.showCursor === 'boolean'
                      ? raw.showCursor
                      : undefined,
            autoCam:
                typeof raw.autoCam === 'boolean'
                    ? raw.autoCam
                    : typeof raw.auto_cam === 'boolean'
                      ? raw.auto_cam
                      : undefined,
            lang: raw.lang === 'en' ? 'en' : raw.lang === 'zh' ? 'zh' : undefined,
        };

        if (rawRematch !== undefined) {
            autoRematchEnabled = rawRematch;
            if (!autoRematchEnabled) {
                clearRematchSchedule();
            }
        }
        if (live.speed !== undefined) {
            applySpeed(live.speed);
        }
        if (live.noFog !== undefined) {
            applyNoFog(live.noFog);
        }
        if (live.cursor !== undefined) {
            if (!overlay && live.cursor && bindings.worldScene) {
                overlay = new AiCarryOverlay({
                    game: bindings.game,
                    localPlayer: bindings.localPlayer,
                    worldScene: bindings.worldScene,
                    renderer: bindings.renderer,
                    hud: bindings.hud,
                    uiScene: bindings.uiScene,
                    sidebarModel: bindings.sidebarModel,
                    playerUi: bindings.playerUi,
                    cursorEnabled: true,
                    autoCamEnabled: live.autoCam ?? cfg.autoCam,
                    lang: live.lang ?? currentLang,
                });
            } else {
                overlay?.setCursorEnabled(live.cursor);
            }
        }
        if (live.autoCam !== undefined) {
            overlay?.setAutoCamEnabled(live.autoCam);
        }
        if (live.lang !== undefined) {
            currentLang = live.lang;
            overlay?.setLang(live.lang);
            updateRematchBannerText();
        }
    };

    const onWindowMessage = (event: MessageEvent) => {
        if (!isAllowedWarRoomOrigin(event.origin)) {
            return;
        }
        const data = event.data;
        if (!data || typeof data !== 'object') return;
        if (data.type === 'aicarry:config') {
            applyLiveConfig(data as Record<string, unknown>);
        }
    };

    const emitIntent = (intent: AiCarryIntent) => {
        overlay?.emitIntent(intent);
    };

    if (typeof window !== 'undefined') {
        (window as any).__aiCarryEmitIntent = emitIntent;
        (window as any).__aiCarryApplyConfig = applyLiveConfig;
        window.addEventListener('message', onWindowMessage);
    }

    return {
        dispose() {
            disposed = true;
            bindings.game?.onEnd?.unsubscribe?.(onGameEnded);
            clearRematchSchedule();
            if (typeof window !== 'undefined') {
                window.removeEventListener('message', onWindowMessage);
                if ((window as any).__aiCarryEmitIntent === emitIntent) {
                    (window as any).__aiCarryEmitIntent = undefined;
                }
                if ((window as any).__aiCarryApplyConfig === applyLiveConfig) {
                    (window as any).__aiCarryApplyConfig = undefined;
                }
            }
            overlay?.dispose();
            overlay = undefined;
        },
    };
}
