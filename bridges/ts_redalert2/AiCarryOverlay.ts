import * as THREE from 'three';
import { Coords } from '../Coords';
import { MapPanningHelper } from '../../engine/util/MapPanningHelper';

/**
 * Virtual AI Cursor + Live Intention Overlay + Auto-Director Camera Pan
 * for AI Carry (AI 代打) inside huangkaoya/ts-redalert2.
 *
 * - Strictly pointer-events: none (zero interference with RA2 input)
 * - Strictly XSS-safe: textContent + SVG DOM APIs only (zero innerHTML with dynamic data)
 * - Strict-origin postMessage support for live War Room controls
 */

export type AiCarryIntentKind =
    | 'deploy'
    | 'place'
    | 'queue'
    | 'attack'
    | 'attack_move'
    | 'focus_fire'
    | 'retreat'
    | 'kite'
    | 'gather'
    | 'dock'
    | 'scout'
    | 'move';

export interface AiCarryIntent {
    kind: AiCarryIntentKind;
    labelZh: string;
    labelEn: string;
    subZh?: string;
    subEn?: string;
    targetTile?: { rx: number; ry: number };
    fromTile?: { rx: number; ry: number };
    itemCode?: string;
    queueHint?: 'structures' | 'defense' | 'infantry' | 'vehicles';
    unitCount?: number;
    priority?: 'low' | 'normal' | 'high';
}

export interface AiCarryLiveConfig {
    speed?: number;
    noFog?: boolean;
    cursor?: boolean;
    autoCam?: boolean;
    autoRematch?: boolean;
    lang?: 'zh' | 'en';
}

type DirectorMode = 'base' | 'advance' | 'frontline' | 'tank_clash' | 'siege';

interface CombatFighterSample {
    rx: number;
    ry: number;
    midRx: number;
    midRy: number;
    isSelf: boolean;
    isHeavy: boolean;
    isBuildingClash: boolean;
}

export interface AiCarryOverlayContext {
    game: any;
    localPlayer?: any;
    worldScene: any;
    renderer: any;
    hud?: any;
    uiScene?: any;
    sidebarModel?: any;
    playerUi?: any;
    cursorEnabled: boolean;
    autoCamEnabled: boolean;
    lang: 'zh' | 'en';
}

interface UnitIntentVector {
    isSelf: boolean;
    isAttack: boolean;
    fromRx: number;
    fromRy: number;
    toRx: number;
    toRy: number;
}

interface RippleFx {
    group: SVGGElement;
    outer: SVGCircleElement;
    inner: SVGCircleElement;
    x: number;
    y: number;
    color: string;
    bornAt: number;
    duration: number;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
const MANUAL_CAMERA_PAUSE_MS = 6000;
const DIRECTOR_SAMPLE_INTERVAL_MS = 350;
const DIRECTOR_SWITCH_HYSTERESIS_MS = 2500;
const DIRECTOR_CLUSTER_RADIUS = 12;
const DIRECTOR_SAME_FIGHT_RADIUS = 14;
const INTENT_HOLD_MS = 3200;
const ARROW_HOLD_MS = 2400;
const MAX_RIPPLES = 10;

const HEAVY_CLASH_CODES = new Set([
    'APOC',
    'SREF',
    'MGTK',
    'MIRG',
    'TESLA',
    'ATESLA',
    'PRISM',
    'V3',
    'HTNK',
    'MTNK',
    'TNKD',
    'ZEP',
    'DTRUCK',
    'ORCA',
    'BEAG',
    'SHAD',
    'NAIRON',
    'NAMISL',
    'GACSPH',
    'GAWEAT',
]);

const DIRECTOR_MODE_META: Record<
    DirectorMode,
    { zh: string; en: string; border: string; glow: string }
> = {
    base: {
        zh: '🎬 导播锁定 · 基地建设',
        en: '🎬 Director · Base Construction',
        border: 'rgba(56, 189, 248, 0.55)',
        glow: 'rgba(56, 189, 248, 0.25)',
    },
    advance: {
        zh: '🎬 导播锁定 · 装甲推进',
        en: '🎬 Director · Armor Advance',
        border: 'rgba(250, 204, 21, 0.65)',
        glow: 'rgba(250, 204, 21, 0.28)',
    },
    frontline: {
        zh: '🎬 导播锁定 · 前线激战',
        en: '🎬 Director · Frontline Skirmish',
        border: 'rgba(251, 146, 60, 0.78)',
        glow: 'rgba(251, 146, 60, 0.35)',
    },
    tank_clash: {
        zh: '🎬 导播锁定 · 装甲交火',
        en: '🎬 Director · Tank Clash',
        border: 'rgba(239, 68, 68, 0.85)',
        glow: 'rgba(239, 68, 68, 0.42)',
    },
    siege: {
        zh: '🎬 导播锁定 · 决胜拆家',
        en: '🎬 Director · Base Siege',
        border: 'rgba(244, 63, 94, 0.92)',
        glow: 'rgba(244, 63, 94, 0.5)',
    },
};

const LEGEND_TEXT = {
    zh: '🔴 红/金虚线: 我方意图   🔵 青/蓝虚线: 敌方意图',
    en: '🔴 Red/Gold: Our Intent   🔵 Cyan/Blue: Enemy Intent',
};

const INTENT_THEME: Record<AiCarryIntentKind, { stroke: string; glow: string; badgeBg: string; icon: string }> = {
    deploy: { stroke: '#38bdf8', glow: 'rgba(56, 189, 248, 0.55)', badgeBg: 'rgba(14, 116, 144, 0.92)', icon: '🏗️' },
    place: { stroke: '#38bdf8', glow: 'rgba(56, 189, 248, 0.55)', badgeBg: 'rgba(12, 74, 110, 0.92)', icon: '🏭' },
    queue: { stroke: '#facc15', glow: 'rgba(250, 204, 21, 0.55)', badgeBg: 'rgba(113, 63, 18, 0.92)', icon: '⚙️' },
    attack: { stroke: '#ff3b30', glow: 'rgba(255, 59, 48, 0.65)', badgeBg: 'rgba(153, 27, 27, 0.94)', icon: '🎯' },
    focus_fire: { stroke: '#ff2d20', glow: 'rgba(255, 45, 32, 0.72)', badgeBg: 'rgba(153, 27, 27, 0.96)', icon: '🔥' },
    attack_move: { stroke: '#fb923c', glow: 'rgba(251, 146, 60, 0.6)', badgeBg: 'rgba(154, 52, 18, 0.92)', icon: '⚔️' },
    kite: { stroke: '#22d3ee', glow: 'rgba(34, 211, 238, 0.6)', badgeBg: 'rgba(21, 94, 117, 0.94)', icon: '⚡' },
    retreat: { stroke: '#22d3ee', glow: 'rgba(34, 211, 238, 0.55)', badgeBg: 'rgba(22, 78, 99, 0.92)', icon: '🛡️' },
    gather: { stroke: '#eab308', glow: 'rgba(234, 179, 8, 0.55)', badgeBg: 'rgba(113, 63, 18, 0.9)', icon: '⛏️' },
    dock: { stroke: '#eab308', glow: 'rgba(234, 179, 8, 0.55)', badgeBg: 'rgba(113, 63, 18, 0.9)', icon: '💰' },
    scout: { stroke: '#34d399', glow: 'rgba(52, 211, 153, 0.55)', badgeBg: 'rgba(6, 95, 70, 0.9)', icon: '📡' },
    move: { stroke: '#60a5fa', glow: 'rgba(96, 165, 250, 0.55)', badgeBg: 'rgba(30, 58, 138, 0.9)', icon: '🚩' },
};

function createSvgEl<K extends keyof SVGElementTagNameMap>(
    tag: K,
    attrs: Record<string, string | number> = {},
): SVGElementTagNameMap[K] {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
        node.setAttribute(k, String(v));
    }
    return node;
}

export class AiCarryOverlay {
    private ctx: AiCarryOverlayContext;
    private panningHelper: MapPanningHelper;

    private rootEl?: HTMLDivElement;
    private svgEl?: SVGSVGElement;
    private arrowGlowPath?: SVGPathElement;
    private arrowMainPath?: SVGPathElement;
    private arrowHeadPolygon?: SVGPolygonElement;
    private reticleGroup?: SVGGElement;
    private reticleRing?: SVGCircleElement;
    private reticleCross?: SVGPathElement;
    private unitIntentLayer?: SVGGElement;
    private rippleLayer?: SVGGElement;

    private cursorEl?: HTMLDivElement;
    private cursorSvgWrap?: HTMLDivElement;
    private pillEl?: HTMLDivElement;
    private pillIconEl?: HTMLSpanElement;
    private pillTitleEl?: HTMLSpanElement;
    private pillSubEl?: HTMLSpanElement;
    private directorPillEl?: HTMLDivElement;
    private legendPillEl?: HTMLDivElement;

    private cursorEnabled: boolean;
    private autoCamEnabled: boolean;
    private lang: 'zh' | 'en';

    private curX = 320;
    private curY = 240;
    private targetX = 320;
    private targetY = 240;
    private clickPressUntil = 0;

    private activeIntent?: AiCarryIntent;
    private activeIntentAt = 0;
    private lastIntentKey = '';
    private lastIntentEmitAt = 0;
    private dashOffset = 0;

    private unitIntentVectors: UnitIntentVector[] = [];
    private lastUnitIntentSampleAt = 0;
    private ripples: RippleFx[] = [];
    private desiredPan?: { x: number; y: number };
    private desiredPanSetAt = 0;
    private manualPauseUntil = 0;

    private lastDirectorSampleAt = 0;
    private directorMode: DirectorMode = 'base';
    private directorLockTile?: { rx: number; ry: number };
    private directorLockActiveCombat = false;
    private directorSwitchedAt = 0;
    private directorLastCombatSeenAt = 0;
    private lastDirectorPillKey = '';

    private rafId?: number;
    private disposed = false;

    private readonly onHumanPointerDown = () => {
        this.manualPauseUntil = performance.now() + MANUAL_CAMERA_PAUSE_MS;
    };
    private readonly onHumanWheel = () => {
        this.manualPauseUntil = performance.now() + MANUAL_CAMERA_PAUSE_MS;
    };
    private readonly onHumanKeyDown = (ev: KeyboardEvent) => {
        if (
            ev.key === 'ArrowUp' ||
            ev.key === 'ArrowDown' ||
            ev.key === 'ArrowLeft' ||
            ev.key === 'ArrowRight'
        ) {
            this.manualPauseUntil = performance.now() + MANUAL_CAMERA_PAUSE_MS;
        }
    };

    constructor(ctx: AiCarryOverlayContext) {
        this.ctx = ctx;
        this.cursorEnabled = ctx.cursorEnabled;
        this.autoCamEnabled = ctx.autoCamEnabled;
        this.lang = ctx.lang;
        this.panningHelper = new MapPanningHelper(ctx.game.map);

        this.mountDom();
        this.bindUserScrollWatchers();
        this.startLoop();
    }

    setCursorEnabled(enabled: boolean): void {
        this.cursorEnabled = Boolean(enabled);
        if (this.rootEl) {
            this.rootEl.style.display = this.cursorEnabled ? 'block' : 'none';
        }
    }

    setAutoCamEnabled(enabled: boolean): void {
        this.autoCamEnabled = Boolean(enabled);
        if (!this.autoCamEnabled) {
            this.desiredPan = undefined;
        }
        this.updateDirectorPill(performance.now());
    }

    setLang(lang: 'zh' | 'en'): void {
        this.lang = lang === 'en' ? 'en' : 'zh';
        if (this.activeIntent) {
            this.updatePillText(this.activeIntent);
        }
        if (this.legendPillEl) {
            this.legendPillEl.textContent = this.lang === 'en' ? LEGEND_TEXT.en : LEGEND_TEXT.zh;
        }
        this.lastDirectorPillKey = '';
        this.updateDirectorPill(performance.now());
    }

    emitIntent(intent: AiCarryIntent): void {
        if (this.disposed || !intent) return;
        const now = performance.now();

        // Throttle rapid duplicate low-priority intents so 5x-10x tick speed looks crisp & deliberate
        const key = `${intent.kind}|${intent.itemCode ?? ''}|${intent.targetTile?.rx ?? ''},${intent.targetTile?.ry ?? ''}`;
        const minGap = intent.priority === 'high' ? 120 : intent.priority === 'low' ? 650 : 280;
        if (key === this.lastIntentKey && now - this.lastIntentEmitAt < minGap) {
            return;
        }
        // Prevent low-priority intents from clobbering a fresh high-priority combat/build callout
        if (
            intent.priority === 'low' &&
            this.activeIntent?.priority === 'high' &&
            now - this.activeIntentAt < 900
        ) {
            return;
        }

        this.lastIntentKey = key;
        this.lastIntentEmitAt = now;
        this.activeIntent = intent;
        this.activeIntentAt = now;

        // Soft camera hint ONLY when no active combat hotspot is locked by the 350ms Auto-Director
        if (
            this.autoCamEnabled &&
            !this.directorLockActiveCombat &&
            now - this.directorLastCombatSeenAt >= DIRECTOR_SWITCH_HYSTERESIS_MS &&
            intent.targetTile &&
            (intent.kind === 'deploy' || intent.kind === 'place') &&
            now - this.directorSwitchedAt >= DIRECTOR_SWITCH_HYSTERESIS_MS
        ) {
            this.requestCameraFocusTile(intent.targetTile.rx, intent.targetTile.ry);
        }

        const screenPt = this.resolveIntentScreenPoint(intent);
        if (screenPt) {
            this.targetX = screenPt.x;
            this.targetY = screenPt.y;
            this.clickPressUntil = now + 150;
            const theme = INTENT_THEME[intent.kind] ?? INTENT_THEME.attack_move;
            if (this.cursorEnabled) {
                this.spawnRipple(screenPt.x, screenPt.y, theme.stroke);
            }
        }

        this.updatePillText(intent);

        // Broadcast latest intent to parent War Room (strict localhost/127.0.0.1 target origin)
        this.postIntentToWarRoom(intent);
    }

    private postIntentToWarRoom(intent: AiCarryIntent): void {
        try {
            if (typeof window === 'undefined' || !window.parent || window.parent === window) {
                return;
            }
            const payload = {
                type: 'aicarry:intent',
                intent: {
                    kind: intent.kind,
                    labelZh: intent.labelZh,
                    labelEn: intent.labelEn,
                    subZh: intent.subZh ?? '',
                    subEn: intent.subEn ?? '',
                    itemCode: intent.itemCode ?? '',
                    unitCount: intent.unitCount ?? 0,
                },
            };
            // Only send to trusted local War Room origin derived from document.referrer
            const ref = document.referrer || '';
            let targetOrigin = 'http://127.0.0.1:8790';
            if (ref.startsWith('http://localhost:8790')) {
                targetOrigin = 'http://localhost:8790';
            } else if (ref.startsWith('http://127.0.0.1:8790')) {
                targetOrigin = 'http://127.0.0.1:8790';
            }
            window.parent.postMessage(payload, targetOrigin);
        } catch {
            // Safe ignore in standalone tab
        }
    }

    private mountDom(): void {
        if (typeof document === 'undefined' || !document.body) return;

        // Clean any stale previous overlay if hot-reloaded
        const existing = document.getElementById('aicarry-overlay-root');
        existing?.remove();

        const root = document.createElement('div');
        root.id = 'aicarry-overlay-root';
        Object.assign(root.style, {
            position: 'fixed',
            inset: '0',
            pointerEvents: 'none',
            zIndex: '9999',
            overflow: 'hidden',
            display: this.cursorEnabled ? 'block' : 'none',
            userSelect: 'none',
        });

        // Full-viewport SVG vector layer (intention arrow + reticle + click ripples)
        const svg = createSvgEl('svg', {
            width: '100%',
            height: '100%',
        });
        Object.assign(svg.style, {
            position: 'absolute',
            inset: '0',
            width: '100%',
            height: '100%',
            overflow: 'visible',
            pointerEvents: 'none',
        });

        const arrowGlow = createSvgEl('path', {
            fill: 'none',
            stroke: 'rgba(255, 59, 48, 0.35)',
            'stroke-width': '7',
            'stroke-linecap': 'round',
            opacity: '0',
        });
        const arrowMain = createSvgEl('path', {
            fill: 'none',
            stroke: '#ff3b30',
            'stroke-width': '2.8',
            'stroke-dasharray': '10 7',
            'stroke-linecap': 'round',
            opacity: '0',
        });
        const arrowHead = createSvgEl('polygon', {
            fill: '#fbbf24',
            stroke: '#7f1d1d',
            'stroke-width': '1',
            opacity: '0',
        });

        // Pulsing tactical reticle at target screen coordinate
        const reticleGroup = createSvgEl('g', { opacity: '0' });
        const reticleRing = createSvgEl('circle', {
            cx: '0',
            cy: '0',
            r: '18',
            fill: 'none',
            stroke: '#fbbf24',
            'stroke-width': '2',
            'stroke-dasharray': '6 4',
        });
        const reticleCross = createSvgEl('path', {
            d: 'M -25 0 L -13 0 M 13 0 L 25 0 M 0 -25 L 0 -13 M 0 13 L 0 25',
            stroke: '#ff3b30',
            'stroke-width': '2.2',
            'stroke-linecap': 'round',
        });
        reticleGroup.appendChild(reticleRing);
        reticleGroup.appendChild(reticleCross);

        const unitIntentLayer = createSvgEl('g');
        const rippleLayer = createSvgEl('g');

        svg.appendChild(unitIntentLayer);
        svg.appendChild(arrowGlow);
        svg.appendChild(arrowMain);
        svg.appendChild(arrowHead);
        svg.appendChild(reticleGroup);
        svg.appendChild(rippleLayer);
        root.appendChild(svg);

        // Glowing Virtual AI Cursor container
        const cursor = document.createElement('div');
        cursor.id = 'aicarry-cursor';
        Object.assign(cursor.style, {
            position: 'absolute',
            left: '0px',
            top: '0px',
            transform: `translate3d(${this.curX}px, ${this.curY}px, 0)`,
            willChange: 'transform',
            pointerEvents: 'none',
        });

        // Crisp Crimson-Gold Soviet RTS Cursor SVG (static markup created via SVG DOM)
        const cursorWrap = document.createElement('div');
        Object.assign(cursorWrap.style, {
            width: '32px',
            height: '32px',
            transformOrigin: '2px 2px',
            transition: 'transform 0.09s ease-out',
            filter: 'drop-shadow(0 0 8px rgba(255, 59, 48, 0.85)) drop-shadow(0 2px 4px rgba(0, 0, 0, 0.85))',
        });

        const cursorSvg = createSvgEl('svg', {
            width: '32',
            height: '32',
            viewBox: '0 0 32 32',
        });
        // Outer metallic gold bevel
        cursorSvg.appendChild(
            createSvgEl('path', {
                d: 'M 2 2 L 26 12 L 16.5 15.5 L 13 25.5 Z',
                fill: '#dc2626',
                stroke: '#fde047',
                'stroke-width': '2.2',
                'stroke-linejoin': 'round',
            }),
        );
        // Inner bright highlight ridge
        cursorSvg.appendChild(
            createSvgEl('path', {
                d: 'M 5.5 5.5 L 21 12 L 14.5 14.3 L 12.2 21 Z',
                fill: '#ef4444',
                stroke: '#ffffff',
                'stroke-width': '0.9',
                'stroke-linejoin': 'round',
                opacity: '0.9',
            }),
        );
        // Glowing AI core dot
        cursorSvg.appendChild(
            createSvgEl('circle', {
                cx: '10.5',
                cy: '11',
                r: '2.1',
                fill: '#fef08a',
            }),
        );
        cursorWrap.appendChild(cursorSvg);

        // Floating bilingual intention pill right beside the cursor
        const pill = document.createElement('div');
        pill.id = 'aicarry-cursor-pill';
        Object.assign(pill.style, {
            position: 'absolute',
            left: '26px',
            top: '18px',
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            padding: '5px 11px',
            borderRadius: '999px',
            background: 'rgba(15, 23, 42, 0.92)',
            border: '1.5px solid rgba(250, 204, 21, 0.78)',
            boxShadow: '0 6px 20px rgba(0, 0, 0, 0.65), 0 0 14px rgba(239, 68, 68, 0.4)',
            color: '#f8fafc',
            fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif',
            fontSize: '12px',
            fontWeight: '700',
            lineHeight: '1.25',
            whiteSpace: 'nowrap',
            letterSpacing: '0.02em',
            opacity: '0',
            transition: 'opacity 0.2s ease',
        });

        const pillIcon = document.createElement('span');
        pillIcon.textContent = '🖱️';
        Object.assign(pillIcon.style, {
            fontSize: '13px',
            lineHeight: '1',
        });

        const textWrap = document.createElement('span');
        Object.assign(textWrap.style, {
            display: 'flex',
            flexDirection: 'column',
            gap: '1px',
        });

        const pillTitle = document.createElement('span');
        pillTitle.textContent = '';
        Object.assign(pillTitle.style, {
            color: '#fefce8',
            fontSize: '12px',
            fontWeight: '800',
        });

        const pillSub = document.createElement('span');
        pillSub.textContent = '';
        Object.assign(pillSub.style, {
            color: '#cbd5e1',
            fontSize: '10px',
            fontWeight: '600',
        });

        textWrap.appendChild(pillTitle);
        textWrap.appendChild(pillSub);
        pill.appendChild(pillIcon);
        pill.appendChild(textWrap);

        cursor.appendChild(cursorWrap);
        cursor.appendChild(pill);
        root.appendChild(cursor);

        // Top-center Esports Director Pill (strictly textContent, pointer-events: none)
        const directorPill = document.createElement('div');
        directorPill.id = 'aicarry-director-pill';
        Object.assign(directorPill.style, {
            position: 'absolute',
            top: '10px',
            left: '50%',
            transform: 'translateX(-50%)',
            pointerEvents: 'none',
            padding: '4px 12px',
            borderRadius: '999px',
            background: 'rgba(9, 13, 24, 0.80)',
            border: '1px solid rgba(56, 189, 248, 0.55)',
            boxShadow: '0 4px 16px rgba(0, 0, 0, 0.55)',
            color: '#f8fafc',
            fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif',
            fontSize: '11px',
            fontWeight: '800',
            lineHeight: '1.3',
            letterSpacing: '0.03em',
            whiteSpace: 'nowrap',
            backdropFilter: 'blur(6px)',
            transition: 'border-color 0.25s ease, box-shadow 0.25s ease',
        });
        directorPill.textContent =
            this.lang === 'en' ? DIRECTOR_MODE_META.base.en : DIRECTOR_MODE_META.base.zh;
        root.appendChild(directorPill);

        // Bottom-left Compact Intent Legend Pill (strictly textContent, pointer-events: none)
        const legendPill = document.createElement('div');
        legendPill.id = 'aicarry-legend-pill';
        Object.assign(legendPill.style, {
            position: 'absolute',
            left: '12px',
            bottom: '12px',
            pointerEvents: 'none',
            padding: '4px 10px',
            borderRadius: '999px',
            background: 'rgba(9, 13, 24, 0.76)',
            border: '1px solid rgba(148, 163, 184, 0.34)',
            boxShadow: '0 4px 14px rgba(0, 0, 0, 0.5)',
            color: '#e2e8f0',
            fontFamily: '"Segoe UI", "Microsoft YaHei", system-ui, sans-serif',
            fontSize: '11px',
            fontWeight: '700',
            lineHeight: '1.3',
            letterSpacing: '0.015em',
            whiteSpace: 'nowrap',
            backdropFilter: 'blur(6px)',
        });
        legendPill.textContent = this.lang === 'en' ? LEGEND_TEXT.en : LEGEND_TEXT.zh;
        root.appendChild(legendPill);

        document.body.appendChild(root);

        this.rootEl = root;
        this.svgEl = svg;
        this.arrowGlowPath = arrowGlow;
        this.arrowMainPath = arrowMain;
        this.arrowHeadPolygon = arrowHead;
        this.reticleGroup = reticleGroup;
        this.reticleRing = reticleRing;
        this.reticleCross = reticleCross;
        this.unitIntentLayer = unitIntentLayer;
        this.rippleLayer = rippleLayer;
        this.cursorEl = cursor;
        this.cursorSvgWrap = cursorWrap;
        this.pillEl = pill;
        this.pillIconEl = pillIcon;
        this.pillTitleEl = pillTitle;
        this.pillSubEl = pillSub;
        this.directorPillEl = directorPill;
        this.legendPillEl = legendPill;

        // Center initial cursor in battlefield
        const vp = this.ctx.worldScene?.viewport;
        if (vp && vp.width > 0 && vp.height > 0) {
            this.curX = vp.x + vp.width * 0.5;
            this.curY = vp.y + vp.height * 0.5;
            this.targetX = this.curX;
            this.targetY = this.curY;
        }
    }

    private bindUserScrollWatchers(): void {
        if (typeof window === 'undefined') return;
        window.addEventListener('pointerdown', this.onHumanPointerDown, { passive: true, capture: true });
        window.addEventListener('wheel', this.onHumanWheel, { passive: true, capture: true });
        window.addEventListener('keydown', this.onHumanKeyDown, { passive: true, capture: true });
    }

    private updatePillText(intent: AiCarryIntent): void {
        if (!this.pillEl || !this.pillTitleEl || !this.pillSubEl || !this.pillIconEl) return;
        const theme = INTENT_THEME[intent.kind] ?? INTENT_THEME.attack_move;
        this.pillIconEl.textContent = theme.icon;

        const primary = this.lang === 'en' ? intent.labelEn : intent.labelZh;
        const secondary = this.lang === 'en' ? intent.subEn || '' : intent.subZh || '';
        this.pillTitleEl.textContent = primary;
        this.pillSubEl.textContent = secondary;
        this.pillSubEl.style.display = secondary ? 'block' : 'none';

        this.pillEl.style.background = theme.badgeBg;
        this.pillEl.style.borderColor = theme.stroke;
        this.pillEl.style.boxShadow = `0 6px 20px rgba(0, 0, 0, 0.65), 0 0 14px ${theme.glow}`;
        this.pillEl.style.opacity = '1';
    }

    private getCanvasRect(): { left: number; top: number; width: number; height: number; scaleX: number; scaleY: number } {
        const canvas: HTMLCanvasElement | null =
            this.ctx.renderer?.getCanvas?.() ?? document.querySelector('canvas');
        const rect = canvas?.getBoundingClientRect?.() ?? {
            left: 0,
            top: 0,
            width: window.innerWidth,
            height: window.innerHeight,
        };
        const uiVp = this.ctx.uiScene?.viewport;
        const logicalW = uiVp?.width || this.ctx.worldScene?.viewport?.width || rect.width || 1;
        const logicalH = uiVp?.height || this.ctx.worldScene?.viewport?.height || rect.height || 1;
        return {
            left: rect.left,
            top: rect.top,
            width: rect.width || logicalW,
            height: rect.height || logicalH,
            scaleX: (rect.width || logicalW) / logicalW,
            scaleY: (rect.height || logicalH) / logicalH,
        };
    }

    private projectTileToClient(
        rx: number,
        ry: number,
        clampToBattlefield: boolean = true,
    ): { x: number; y: number; inView: boolean } | undefined {
        const worldScene = this.ctx.worldScene;
        const game = this.ctx.game;
        if (!worldScene?.camera || !worldScene?.viewport || !game?.map?.tiles) {
            return undefined;
        }
        const tile =
            game.map.tiles.getByMapCoords(Math.round(rx), Math.round(ry)) ??
            game.map.tiles.getPlaceholderTile(Math.round(rx), Math.round(ry));
        const z = tile?.z ?? 0;
        const worldPt = Coords.tile3dToWorld(rx + 0.5, ry + 0.5, z);
        const projected = new THREE.Vector3(worldPt.x, worldPt.y, worldPt.z).project(worldScene.camera);
        if (!Number.isFinite(projected.x) || !Number.isFinite(projected.y)) {
            return undefined;
        }

        const vp = worldScene.viewport;
        const rawVx = vp.x + ((projected.x + 1) / 2) * vp.width;
        const rawVy = vp.y + ((1 - projected.y) / 2) * vp.height;
        const inView =
            rawVx >= vp.x + 8 &&
            rawVx <= vp.x + vp.width - 8 &&
            rawVy >= vp.y + 8 &&
            rawVy <= vp.y + vp.height - 8;

        const vx = clampToBattlefield
            ? Math.max(vp.x + 28, Math.min(vp.x + vp.width - 28, rawVx))
            : rawVx;
        const vy = clampToBattlefield
            ? Math.max(vp.y + 28, Math.min(vp.y + vp.height - 28, rawVy))
            : rawVy;

        const rect = this.getCanvasRect();
        return {
            x: rect.left + vx * rect.scaleX,
            y: rect.top + vy * rect.scaleY,
            inView,
        };
    }

    private projectSidebarActionPoint(
        itemCode?: string,
        queueHint?: 'structures' | 'defense' | 'infantry' | 'vehicles',
    ): { x: number; y: number } {
        const rect = this.getCanvasRect();
        const sidebarWidth = (this.ctx.hud?.sidebarWidth ?? 168) * rect.scaleX;

        // 1. Read-only lookup of exact sidebar cameo slot if currently visible in the active tab
        try {
            const sidebarModel = this.ctx.sidebarModel ?? this.ctx.playerUi?.sidebarModel;
            const sidebarCard = this.ctx.hud?.sidebarCard;
            const uiScene = this.ctx.uiScene;
            if (itemCode && sidebarModel?.activeTab?.items && sidebarCard && uiScene?.viewport) {
                const upper = itemCode.toUpperCase();
                const itemIndex = sidebarModel.activeTab.items.findIndex(
                    (it: any) => String(it?.target?.rules?.name || '').toUpperCase() === upper,
                );
                if (itemIndex !== -1) {
                    const pagingOffset = sidebarCard.pagingOffset ?? 0;
                    const slotIndex = itemIndex - pagingOffset;
                    const slotContainer = sidebarCard.slotContainers?.[slotIndex];
                    if (slotContainer?.get3DObject) {
                        const slotSize = sidebarCard.getSlotSize?.() ?? { width: 60, height: 48 };
                        const pt = new THREE.Vector3(slotSize.width / 2, slotSize.height / 2, 0);
                        slotContainer.get3DObject().localToWorld(pt);
                        const cam = uiScene.getCamera?.() ?? uiScene.camera;
                        if (cam) {
                            pt.project(cam);
                            const vp = uiScene.viewport;
                            const vx = vp.x + ((pt.x + 1) / 2) * vp.width;
                            const vy = vp.y + ((1 - pt.y) / 2) * vp.height;
                            if (Number.isFinite(vx) && Number.isFinite(vy)) {
                                return {
                                    x: rect.left + vx * rect.scaleX,
                                    y: rect.top + vy * rect.scaleY,
                                };
                            }
                        }
                    }
                }
            }
        } catch {
            // Fall through cleanly to deterministic Soviet right sidebar cameo geometry
        }

        // 2. Deterministic Soviet right sidebar cameo grid position by queue category
        const colOffset = queueHint === 'defense' || queueHint === 'vehicles' ? 0.34 : 0.68;
        const rowY =
            queueHint === 'structures'
                ? 255
                : queueHint === 'defense'
                  ? 295
                  : queueHint === 'infantry'
                    ? 345
                    : 395;
        return {
            x: rect.left + rect.width - sidebarWidth * colOffset,
            y: Math.min(rect.top + rect.height - 80, rect.top + rowY * rect.scaleY),
        };
    }

    private resolveIntentScreenPoint(intent: AiCarryIntent): { x: number; y: number } | undefined {
        if (intent.kind === 'queue') {
            return this.projectSidebarActionPoint(intent.itemCode, intent.queueHint);
        }
        if (intent.targetTile) {
            const pt = this.projectTileToClient(intent.targetTile.rx, intent.targetTile.ry, true);
            if (pt) return { x: pt.x, y: pt.y };
        }
        if (intent.fromTile) {
            const pt = this.projectTileToClient(intent.fromTile.rx, intent.fromTile.ry, true);
            if (pt) return { x: pt.x, y: pt.y };
        }
        return undefined;
    }

    private requestCameraFocusTile(rx: number, ry: number): void {
        try {
            const pan = this.panningHelper.computeCameraPanFromTile(rx, ry);
            if (Number.isFinite(pan.x) && Number.isFinite(pan.y)) {
                this.desiredPan = pan;
                this.desiredPanSetAt = performance.now();
            }
        } catch {
            // Safe ignore
        }
    }

    private spawnRipple(x: number, y: number, color: string): void {
        if (!this.rippleLayer) return;
        const group = createSvgEl('g');
        const outer = createSvgEl('circle', {
            cx: x.toFixed(1),
            cy: y.toFixed(1),
            r: '6',
            fill: 'none',
            stroke: color,
            'stroke-width': '2.6',
            opacity: '0.95',
        });
        const inner = createSvgEl('circle', {
            cx: x.toFixed(1),
            cy: y.toFixed(1),
            r: '3',
            fill: color,
            opacity: '0.4',
        });
        group.appendChild(outer);
        group.appendChild(inner);
        this.rippleLayer.appendChild(group);

        this.ripples.push({
            group,
            outer,
            inner,
            x,
            y,
            color,
            bornAt: performance.now(),
            duration: 620,
        });

        while (this.ripples.length > MAX_RIPPLES) {
            const old = this.ripples.shift();
            old?.group.remove();
        }
    }

    private startLoop(): void {
        const tick = (now: number) => {
            if (this.disposed) return;
            this.updateFrame(now);
            this.rafId = requestAnimationFrame(tick);
        };
        this.rafId = requestAnimationFrame(tick);
    }

    private updateDirectorPill(now: number): void {
        if (!this.directorPillEl) return;

        // Center pill cleanly over the battlefield canvas (excluding right RA2 sidebar)
        const vp = this.ctx.worldScene?.viewport;
        if (vp && vp.width > 0) {
            const rect = this.getCanvasRect();
            const centerX = rect.left + (vp.x + vp.width * 0.5) * rect.scaleX;
            if (Number.isFinite(centerX) && centerX > 80) {
                this.directorPillEl.style.left = `${centerX.toFixed(0)}px`;
            }
        }

        const isPausedManual = this.autoCamEnabled && now < this.manualPauseUntil;
        const key = `${this.lang}|${this.autoCamEnabled ? 1 : 0}|${isPausedManual ? 1 : 0}|${this.directorMode}`;
        if (key === this.lastDirectorPillKey) return;
        this.lastDirectorPillKey = key;

        if (!this.autoCamEnabled) {
            this.directorPillEl.textContent =
                this.lang === 'en' ? '🎬 Free Camera · Manual' : '🎬 自由视角 · 手动控制';
            this.directorPillEl.style.borderColor = 'rgba(148, 163, 184, 0.45)';
            this.directorPillEl.style.boxShadow = '0 4px 14px rgba(0, 0, 0, 0.5)';
            return;
        }
        if (isPausedManual) {
            this.directorPillEl.textContent =
                this.lang === 'en' ? '🎬 Director Paused · Manual Look' : '🎬 导播暂歇 · 手动观察中';
            this.directorPillEl.style.borderColor = 'rgba(148, 163, 184, 0.55)';
            this.directorPillEl.style.boxShadow = '0 4px 14px rgba(0, 0, 0, 0.5)';
            return;
        }

        const meta = DIRECTOR_MODE_META[this.directorMode] ?? DIRECTOR_MODE_META.base;
        this.directorPillEl.textContent = this.lang === 'en' ? meta.en : meta.zh;
        this.directorPillEl.style.borderColor = meta.border;
        this.directorPillEl.style.boxShadow = `0 4px 16px rgba(0, 0, 0, 0.6), 0 0 12px ${meta.glow}`;
    }

    private sampleCombatHotspotDirector(now: number): void {
        const game = this.ctx.game;
        if (!game?.getCombatants) return;
        const localPlayer = this.ctx.localPlayer;

        const fighters: CombatFighterSample[] = [];
        const ownArmorUnits: Array<{ rx: number; ry: number }> = [];
        const ownCombatUnits: Array<{ rx: number; ry: number }> = [];
        const ownBuildings: Array<{ rx: number; ry: number; isConYard: boolean }> = [];

        try {
            const combatants: any[] = game.getCombatants() ?? [];
            for (const player of combatants) {
                if (!player || player.defeated || player.isObserver) continue;
                const isSelf = localPlayer ? player === localPlayer : !player.isAi;
                const objs: any[] = player.getOwnedObjects?.() ?? [];

                for (const obj of objs) {
                    if (!obj || !obj.isSpawned || obj.isDestroyed) continue;
                    const tile = obj.tile;
                    if (!tile || !Number.isFinite(tile.rx) || !Number.isFinite(tile.ry)) continue;

                    const code = String(obj.name || '').toUpperCase();
                    const isBuilding = Boolean(obj.isBuilding?.());
                    const isVehicleOrAir = Boolean(obj.isVehicle?.() || obj.isAircraft?.());
                    const isInfantry = Boolean(obj.isInfantry?.());

                    // Collect own army & base positions for calm-phase director tracking
                    if (isSelf) {
                        if (isBuilding) {
                            ownBuildings.push({
                                rx: tile.rx,
                                ry: tile.ry,
                                isConYard: Boolean(obj.rules?.constructionYard) || code.endsWith('CNST'),
                            });
                        } else {
                            const isHarvester = Boolean(obj.rules?.harvester) || code === 'HARV' || code === 'CMIN';
                            const isMcv = Boolean(obj.rules?.deploysInto) || code === 'MCV' || code === 'SMCV' || code === 'AMCV';
                            if (!isHarvester && !isMcv) {
                                if (isVehicleOrAir) {
                                    ownArmorUnits.push({ rx: tile.rx, ry: tile.ry });
                                    ownCombatUnits.push({ rx: tile.rx, ry: tile.ry });
                                } else if (isInfantry) {
                                    ownCombatUnits.push({ rx: tile.rx, ry: tile.ry });
                                }
                            }
                        }
                    }

                    // Active combat check across ALL combatants via attackTrait.currentTarget
                    const atkTarget = obj.attackTrait?.currentTarget;
                    if (!atkTarget) continue;

                    const targetObj = atkTarget.obj;
                    const targetTile = targetObj?.tile ?? atkTarget.tile;
                    const targetCode = String(targetObj?.name || '').toUpperCase();
                    const targetIsBuilding = Boolean(targetObj?.isBuilding?.());
                    const hasValidTargetTile =
                        Boolean(targetTile) && Number.isFinite(targetTile.rx) && Number.isFinite(targetTile.ry);
                    const midRx = hasValidTargetTile ? (tile.rx + targetTile.rx) * 0.5 : tile.rx;
                    const midRy = hasValidTargetTile ? (tile.ry + targetTile.ry) * 0.5 : tile.ry;

                    const isHeavy =
                        HEAVY_CLASH_CODES.has(code) ||
                        HEAVY_CLASH_CODES.has(targetCode) ||
                        isVehicleOrAir ||
                        Boolean(targetObj?.isVehicle?.() || targetObj?.isAircraft?.());

                    fighters.push({
                        rx: tile.rx,
                        ry: tile.ry,
                        midRx,
                        midRy,
                        isSelf,
                        isHeavy,
                        isBuildingClash: isBuilding || targetIsBuilding,
                    });
                }
            }
        } catch {
            // Safe ignore on transient engine state
        }

        // Case 1: Active firefight(s) — score clusters & smoothly track the #1 hottest clash!
        if (fighters.length > 0) {
            let bestCluster:
                | { rx: number; ry: number; score: number; mode: DirectorMode }
                | undefined;

            for (const seed of fighters) {
                let clusterCount = 0;
                let heavyCount = 0;
                let hasBuildingClash = false;
                let hasSelf = false;
                let sumX = 0;
                let sumY = 0;

                for (const f of fighters) {
                    if (Math.hypot(f.midRx - seed.midRx, f.midRy - seed.midRy) <= DIRECTOR_CLUSTER_RADIUS) {
                        clusterCount += 1;
                        if (f.isHeavy) heavyCount += 1;
                        if (f.isBuildingClash) hasBuildingClash = true;
                        if (f.isSelf) hasSelf = true;
                        sumX += f.midRx;
                        sumY += f.midRy;
                    }
                }

                // Exact combat-hotspot scoring:
                // +50 Apocalypse/Prism/Tesla/Tank clash, +60 Building under fire, +15 per nearby fighting unit
                let score = clusterCount * 15;
                if (heavyCount > 0) score += 50 + Math.min(30, (heavyCount - 1) * 8);
                if (hasBuildingClash) score += 60;
                if (hasSelf) score += 12;

                const mode: DirectorMode = hasBuildingClash
                    ? 'siege'
                    : heavyCount > 0
                      ? 'tank_clash'
                      : 'frontline';

                if (!bestCluster || score > bestCluster.score) {
                    bestCluster = {
                        rx: sumX / Math.max(1, clusterCount),
                        ry: sumY / Math.max(1, clusterCount),
                        score,
                        mode,
                    };
                }
            }

            if (bestCluster) {
                this.directorLastCombatSeenAt = now;
                const curLock = this.directorLockTile;
                const distFromCur = curLock
                    ? Math.hypot(bestCluster.rx - curLock.rx, bestCluster.ry - curLock.ry)
                    : Number.POSITIVE_INFINITY;

                if (this.directorLockActiveCombat && curLock && distFromCur <= DIRECTOR_SAME_FIGHT_RADIUS) {
                    // Same battle: smoothly drift centroid without switching hysteresis reset
                    this.directorLockTile = {
                        rx: curLock.rx * 0.65 + bestCluster.rx * 0.35,
                        ry: curLock.ry * 0.65 + bestCluster.ry * 0.35,
                    };
                    this.directorMode = bestCluster.mode;
                } else {
                    const curStillFighting =
                        Boolean(this.directorLockActiveCombat && curLock) &&
                        fighters.some(
                            (f) => Math.hypot(f.midRx - curLock!.rx, f.midRy - curLock!.ry) <= 16,
                        );
                    const hysteresisHold =
                        curStillFighting && now - this.directorSwitchedAt < DIRECTOR_SWITCH_HYSTERESIS_MS;

                    if (!hysteresisHold) {
                        this.directorLockTile = { rx: bestCluster.rx, ry: bestCluster.ry };
                        this.directorLockActiveCombat = true;
                        this.directorMode = bestCluster.mode;
                        this.directorSwitchedAt = now;
                    }
                }

                if (this.autoCamEnabled && this.directorLockTile) {
                    this.requestCameraFocusTile(this.directorLockTile.rx, this.directorLockTile.ry);
                }
                this.updateDirectorPill(now);
                return;
            }
        }

        // Case 2: Combat just ended — hold on the smoking battleground briefly before gliding back
        if (
            this.directorLockActiveCombat &&
            now - this.directorLastCombatSeenAt < DIRECTOR_SWITCH_HYSTERESIS_MS
        ) {
            this.updateDirectorPill(now);
            return;
        }
        this.directorLockActiveCombat = false;

        // Compute own base anchor
        let baseTile: { rx: number; ry: number } | undefined;
        const conYard = ownBuildings.find((b) => b.isConYard);
        if (conYard) {
            baseTile = { rx: conYard.rx, ry: conYard.ry };
        } else if (ownBuildings.length > 0) {
            let bx = 0;
            let by = 0;
            for (const b of ownBuildings) {
                bx += b.rx;
                by += b.ry;
            }
            baseTile = { rx: bx / ownBuildings.length, ry: by / ownBuildings.length };
        }

        // Follow main armored strike spearhead once moving out, otherwise follow base construction
        let nextTile: { rx: number; ry: number } | undefined;
        let nextMode: DirectorMode = 'base';
        const spearheadPool = ownArmorUnits.length >= 2 ? ownArmorUnits : ownCombatUnits.length >= 4 ? ownCombatUnits : [];

        if (spearheadPool.length > 0) {
            // Focus on the leading half of the strike force (farthest from own base)
            const sorted = baseTile
                ? [...spearheadPool].sort(
                      (a, b) =>
                          Math.hypot(b.rx - baseTile!.rx, b.ry - baseTile!.ry) -
                          Math.hypot(a.rx - baseTile!.rx, a.ry - baseTile!.ry),
                  )
                : spearheadPool;
            const leadCount = Math.max(1, Math.ceil(sorted.length * 0.5));
            let sx = 0;
            let sy = 0;
            for (let i = 0; i < leadCount; i++) {
                sx += sorted[i].rx;
                sy += sorted[i].ry;
            }
            const spearTile = { rx: sx / leadCount, ry: sy / leadCount };
            const distFromBase = baseTile
                ? Math.hypot(spearTile.rx - baseTile.rx, spearTile.ry - baseTile.ry)
                : 999;
            if (distFromBase >= 11 || ownArmorUnits.length >= 3) {
                nextTile = spearTile;
                nextMode = 'advance';
            }
        }

        if (!nextTile && baseTile) {
            nextTile = baseTile;
            nextMode = 'base';
        }

        if (nextTile) {
            const curLock = this.directorLockTile;
            const dist = curLock ? Math.hypot(nextTile.rx - curLock.rx, nextTile.ry - curLock.ry) : 999;
            if (!curLock || dist <= DIRECTOR_SAME_FIGHT_RADIUS) {
                this.directorLockTile = curLock
                    ? { rx: curLock.rx * 0.72 + nextTile.rx * 0.28, ry: curLock.ry * 0.72 + nextTile.ry * 0.28 }
                    : nextTile;
                this.directorMode = nextMode;
            } else if (now - this.directorSwitchedAt >= DIRECTOR_SWITCH_HYSTERESIS_MS) {
                this.directorLockTile = nextTile;
                this.directorMode = nextMode;
                this.directorSwitchedAt = now;
            }

            if (this.autoCamEnabled && this.directorLockTile) {
                this.requestCameraFocusTile(this.directorLockTile.rx, this.directorLockTile.ry);
            }
        }
        this.updateDirectorPill(now);
    }

    private updateFrame(now: number): void {
        // 1. 350ms Esports Combat-Hotspot Auto-Director sampling across ALL combatants
        if (now - this.lastDirectorSampleAt >= DIRECTOR_SAMPLE_INTERVAL_MS) {
            this.lastDirectorSampleAt = now;
            this.sampleCombatHotspotDirector(now);
        }

        // 2. Smooth camera easing to the locked hotspot (pauses 6s whenever human drags/scrolls/uses arrows)
        if (
            this.autoCamEnabled &&
            this.desiredPan &&
            now >= this.manualPauseUntil &&
            now - this.desiredPanSetAt < 5000 &&
            this.ctx.worldScene?.cameraPan
        ) {
            const cameraPan = this.ctx.worldScene.cameraPan;
            const curPan = cameraPan.getPan();
            const dx = this.desiredPan.x - curPan.x;
            const dy = this.desiredPan.y - curPan.y;
            const dist = Math.hypot(dx, dy);
            if (dist > 48) {
                const factor = dist > 520 ? 0.085 : dist > 180 ? 0.062 : 0.045;
                cameraPan.setPan({
                    x: curPan.x + dx * factor,
                    y: curPan.y + dy * factor,
                });
            }
        }

        if (!this.cursorEnabled) return;

        this.updateDirectorPill(now);

        // 2. Re-project active world intent every frame so cursor & arrow stay locked to tiles as camera pans!
        const intent = this.activeIntent;
        const intentAge = now - this.activeIntentAt;
        if (intent && intentAge < INTENT_HOLD_MS) {
            const freshPt = this.resolveIntentScreenPoint(intent);
            if (freshPt) {
                this.targetX = freshPt.x;
                this.targetY = freshPt.y;
            }
        }

        // 3. Smoothly glide virtual AI cursor toward target (high-APM fluid motion)
        const lerp = 0.22;
        this.curX += (this.targetX - this.curX) * lerp;
        this.curY += (this.targetY - this.curY) * lerp;

        if (this.cursorEl) {
            this.cursorEl.style.transform = `translate3d(${this.curX.toFixed(1)}px, ${this.curY.toFixed(1)}px, 0)`;
        }
        if (this.cursorSvgWrap) {
            const pressed = now < this.clickPressUntil;
            this.cursorSvgWrap.style.transform = pressed ? 'scale(0.84)' : 'scale(1)';
        }

        // Flip floating bilingual pill automatically near right/bottom edges so it NEVER clips
        if (this.pillEl) {
            const vw = window.innerWidth || 1280;
            const vh = window.innerHeight || 720;
            const pillW = this.pillEl.offsetWidth || 180;
            const nearRight = this.curX + pillW + 44 > vw;
            const nearBottom = this.curY + 68 > vh;
            this.pillEl.style.left = nearRight ? `${-(pillW + 14)}px` : '26px';
            this.pillEl.style.top = nearBottom ? '-34px' : '18px';
            if (intentAge > INTENT_HOLD_MS) {
                this.pillEl.style.opacity = '0.28';
            }
        }

        // 4. Update live BOTH-SIDES unit dashed intention lines (Red/Gold ours + Cyan/Blue enemy)
        this.updateUnitIntentOverlay(now);

        // 5. Update animated dashed tactical intention arrow + target crosshair reticle
        this.updateVectorOverlay(now, intent, intentAge);

        // 6. Update click ripple bursts
        for (let i = this.ripples.length - 1; i >= 0; i--) {
            const r = this.ripples[i];
            const progress = (now - r.bornAt) / r.duration;
            if (progress >= 1) {
                r.group.remove();
                this.ripples.splice(i, 1);
                continue;
            }
            const eased = 1 - Math.pow(1 - progress, 3);
            r.outer.setAttribute('r', (8 + eased * 34).toFixed(1));
            r.outer.setAttribute('opacity', ((1 - progress) * 0.9).toFixed(2));
            r.inner.setAttribute('r', (3 + eased * 14).toFixed(1));
            r.inner.setAttribute('opacity', ((1 - progress) * 0.35).toFixed(2));
        }
    }

    private extractUnitTargetTile(unit: any): { rx: number; ry: number; isAttack: boolean } | undefined {
        try {
            // 1. Active weapon/attack target (highest priority)
            const atkTarget = unit?.attackTrait?.currentTarget;
            if (atkTarget) {
                const tTile = atkTarget.obj?.tile ?? atkTarget.tile;
                if (tTile && Number.isFinite(tTile.rx) && Number.isFinite(tTile.ry)) {
                    return { rx: tTile.rx, ry: tTile.ry, isAttack: true };
                }
            }
            // 2. Engine native targetLinesConfig (populated for Attack, Move, AttackMove, Gather, etc.)
            const tl = unit?.unitOrderTrait?.targetLinesConfig;
            if (tl) {
                const tTile =
                    tl.target?.tile ??
                    (Array.isArray(tl.pathNodes) && tl.pathNodes.length > 0
                        ? tl.pathNodes[tl.pathNodes.length - 1]?.tile
                        : undefined);
                if (tTile && Number.isFinite(tTile.rx) && Number.isFinite(tTile.ry)) {
                    return { rx: tTile.rx, ry: tTile.ry, isAttack: Boolean(tl.isAttack) };
                }
            }
            // 3. Active MoveTrait waypoint fallback
            const wp = unit?.moveTrait?.currentWaypoint;
            const wpTile = wp?.tile ?? wp?.node?.tile;
            if (wpTile && Number.isFinite(wpTile.rx) && Number.isFinite(wpTile.ry)) {
                return { rx: wpTile.rx, ry: wpTile.ry, isAttack: false };
            }
        } catch {
            // Safe ignore
        }
        return undefined;
    }

    private sampleUnitIntentVectors(): void {
        const game = this.ctx.game;
        if (!game?.getCombatants) return;
        const localPlayer = this.ctx.localPlayer;
        const ownVecs: Array<UnitIntentVector & { prio: number }> = [];
        const enemyVecs: Array<UnitIntentVector & { prio: number }> = [];

        try {
            const combatants: any[] = game.getCombatants() ?? [];
            for (const player of combatants) {
                if (!player || player.defeated || player.isObserver) continue;
                const isSelf = localPlayer ? player === localPlayer : !player.isAi;
                const objs: any[] = player.getOwnedObjects?.() ?? [];
                for (const obj of objs) {
                    if (!obj || !obj.isSpawned || obj.isDestroyed) continue;
                    // Include mobile combat units (vehicles, infantry, aircraft) and firing defense turrets
                    const isMobile = Boolean(obj.isUnit?.() || obj.isVehicle?.() || obj.isInfantry?.() || obj.isAircraft?.());
                    const isDefense = Boolean(obj.isBuilding?.() && obj.attackTrait?.currentTarget);
                    if (!isMobile && !isDefense) continue;
                    const srcTile = obj.tile;
                    if (!srcTile || !Number.isFinite(srcTile.rx) || !Number.isFinite(srcTile.ry)) continue;

                    const dest = this.extractUnitTargetTile(obj);
                    if (!dest) continue;
                    const dist = Math.hypot(dest.rx - srcTile.rx, dest.ry - srcTile.ry);
                    if (dist < 2.2) continue;

                    const prio =
                        (dest.isAttack ? 100 : 10) +
                        (obj.isVehicle?.() || obj.isAircraft?.() ? 30 : 0) +
                        Math.min(25, dist * 0.5);
                    const rec = {
                        isSelf,
                        isAttack: dest.isAttack,
                        fromRx: srcTile.rx,
                        fromRy: srcTile.ry,
                        toRx: dest.rx,
                        toRy: dest.ry,
                        prio,
                    };
                    if (isSelf) {
                        ownVecs.push(rec);
                    } else {
                        enemyVecs.push(rec);
                    }
                }
            }
        } catch {
            // Safe ignore on transient engine state
        }

        const dedupAndCap = (list: Array<UnitIntentVector & { prio: number }>, cap: number): UnitIntentVector[] => {
            list.sort((a, b) => b.prio - a.prio);
            const out: UnitIntentVector[] = [];
            for (const item of list) {
                if (out.length >= cap) break;
                // Avoid stacking near-identical vectors from adjacent units heading to the same target
                const tooClose = out.some(
                    (o) =>
                        Math.hypot(o.fromRx - item.fromRx, o.fromRy - item.fromRy) < 2.6 &&
                        Math.hypot(o.toRx - item.toRx, o.toRy - item.toRy) < 3.5,
                );
                if (!tooClose) {
                    out.push(item);
                }
            }
            return out;
        };

        this.unitIntentVectors = [...dedupAndCap(ownVecs, 14), ...dedupAndCap(enemyVecs, 14)];
    }

    private updateUnitIntentOverlay(now: number): void {
        if (!this.unitIntentLayer) return;
        if (now - this.lastUnitIntentSampleAt >= 140) {
            this.lastUnitIntentSampleAt = now;
            this.sampleUnitIntentVectors();
        }

        // Rebuild lightweight SVG vector nodes each frame so lines stay pixel-locked as camera pans
        while (this.unitIntentLayer.firstChild) {
            this.unitIntentLayer.removeChild(this.unitIntentLayer.firstChild);
        }
        if (this.unitIntentVectors.length === 0) return;

        const march = -((now * 0.036) % 28);
        for (const v of this.unitIntentVectors) {
            const p1 = this.projectTileToClient(v.fromRx, v.fromRy, false);
            const p2 = this.projectTileToClient(v.toRx, v.toRy, false);
            if (!p1 || !p2) continue;
            if (!p1.inView && !p2.inView) continue;

            const dx = p2.x - p1.x;
            const dy = p2.y - p1.y;
            const len = Math.hypot(dx, dy);
            if (len < 16) continue;

            // Color coding: Ours = Crimson (#ff3b30) attack / Gold (#fbbf24) advance
            //               Enemy = Electric Cyan (#00e5ff) attack / Sky Blue (#38bdf8) advance
            const stroke = v.isSelf
                ? v.isAttack
                    ? '#ff3b30'
                    : '#fbbf24'
                : v.isAttack
                  ? '#00e5ff'
                  : '#38bdf8';

            const line = createSvgEl('line', {
                x1: p1.x.toFixed(1),
                y1: p1.y.toFixed(1),
                x2: p2.x.toFixed(1),
                y2: p2.y.toFixed(1),
                stroke,
                'stroke-width': v.isAttack ? '2.2' : '1.7',
                'stroke-dasharray': v.isAttack ? '7 5' : '6 6',
                'stroke-dashoffset': march.toFixed(1),
                'stroke-linecap': 'round',
                opacity: v.isAttack ? '0.88' : '0.68',
            });
            this.unitIntentLayer.appendChild(line);

            // Compact directional arrowhead at destination
            const ux = dx / len;
            const uy = dy / len;
            const px = -uy;
            const py = ux;
            const tipX = p2.x;
            const tipY = p2.y;
            const baseX = tipX - ux * 9.5;
            const baseY = tipY - uy * 9.5;
            const head = createSvgEl('polygon', {
                points: `${tipX.toFixed(1)},${tipY.toFixed(1)} ${(baseX + px * 4.5).toFixed(1)},${(baseY + py * 4.5).toFixed(1)} ${(baseX - px * 4.5).toFixed(1)},${(baseY - py * 4.5).toFixed(1)}`,
                fill: stroke,
                opacity: v.isAttack ? '0.92' : '0.75',
            });
            this.unitIntentLayer.appendChild(head);

            if (v.isAttack) {
                const dot = createSvgEl('circle', {
                    cx: tipX.toFixed(1),
                    cy: tipY.toFixed(1),
                    r: '3.2',
                    fill: 'none',
                    stroke,
                    'stroke-width': '1.6',
                    opacity: '0.85',
                });
                this.unitIntentLayer.appendChild(dot);
            }
        }
    }

    private updateVectorOverlay(now: number, intent: AiCarryIntent | undefined, intentAge: number): void {
        if (
            !this.arrowGlowPath ||
            !this.arrowMainPath ||
            !this.arrowHeadPolygon ||
            !this.reticleGroup ||
            !this.reticleRing ||
            !this.reticleCross
        ) {
            return;
        }

        const showArrow =
            Boolean(intent && intentAge < ARROW_HOLD_MS && intent.fromTile && intent.targetTile && intent.kind !== 'queue');
        const showReticle =
            Boolean(
                intent &&
                    intentAge < ARROW_HOLD_MS &&
                    intent.targetTile &&
                    (intent.kind === 'focus_fire' ||
                        intent.kind === 'attack' ||
                        intent.kind === 'attack_move' ||
                        intent.kind === 'place'),
            );

        const theme = intent ? INTENT_THEME[intent.kind] ?? INTENT_THEME.attack_move : INTENT_THEME.attack_move;
        const fade = intentAge > ARROW_HOLD_MS - 500 ? Math.max(0, (ARROW_HOLD_MS - intentAge) / 500) : 1;

        if (showArrow && intent?.fromTile && intent.targetTile) {
            const fromPt = this.projectTileToClient(intent.fromTile.rx, intent.fromTile.ry, true);
            const toPt = this.projectTileToClient(intent.targetTile.rx, intent.targetTile.ry, true);
            if (fromPt && toPt && Math.hypot(toPt.x - fromPt.x, toPt.y - fromPt.y) > 22) {
                const dx = toPt.x - fromPt.x;
                const dy = toPt.y - fromPt.y;
                const dist = Math.hypot(dx, dy);
                // Slight tactical arc curve so the arrow looks super sleek
                const bend = Math.min(48, dist * 0.14);
                const mx = (fromPt.x + toPt.x) * 0.5 - (dy / dist) * bend * 0.35;
                const my = (fromPt.y + toPt.y) * 0.5 + (dx / dist) * bend * 0.35;

                const d = `M ${fromPt.x.toFixed(1)} ${fromPt.y.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${toPt.x.toFixed(1)} ${toPt.y.toFixed(1)}`;
                this.dashOffset = (this.dashOffset - 1.35) % 34;

                this.arrowGlowPath.setAttribute('d', d);
                this.arrowGlowPath.setAttribute('stroke', theme.glow);
                this.arrowGlowPath.setAttribute('opacity', (0.65 * fade).toFixed(2));

                this.arrowMainPath.setAttribute('d', d);
                this.arrowMainPath.setAttribute('stroke', theme.stroke);
                this.arrowMainPath.setAttribute('stroke-dashoffset', this.dashOffset.toFixed(1));
                this.arrowMainPath.setAttribute('opacity', (0.95 * fade).toFixed(2));

                // Compute arrowhead triangle tangent to curve end
                const tx = toPt.x - mx;
                const ty = toPt.y - my;
                const tLen = Math.max(1, Math.hypot(tx, ty));
                const ux = tx / tLen;
                const uy = ty / tLen;
                const px = -uy;
                const py = ux;
                const tipX = toPt.x;
                const tipY = toPt.y;
                const baseX = tipX - ux * 15;
                const baseY = tipY - uy * 15;
                const p1 = `${tipX.toFixed(1)},${tipY.toFixed(1)}`;
                const p2 = `${(baseX + px * 7.5).toFixed(1)},${(baseY + py * 7.5).toFixed(1)}`;
                const p3 = `${(baseX - px * 7.5).toFixed(1)},${(baseY - py * 7.5).toFixed(1)}`;
                this.arrowHeadPolygon.setAttribute('points', `${p1} ${p2} ${p3}`);
                this.arrowHeadPolygon.setAttribute('fill', theme.stroke);
                this.arrowHeadPolygon.setAttribute('opacity', fade.toFixed(2));
            } else {
                this.arrowGlowPath.setAttribute('opacity', '0');
                this.arrowMainPath.setAttribute('opacity', '0');
                this.arrowHeadPolygon.setAttribute('opacity', '0');
            }
        } else {
            this.arrowGlowPath.setAttribute('opacity', '0');
            this.arrowMainPath.setAttribute('opacity', '0');
            this.arrowHeadPolygon.setAttribute('opacity', '0');
        }

        if (showReticle && intent?.targetTile) {
            const toPt = this.projectTileToClient(intent.targetTile.rx, intent.targetTile.ry, true);
            if (toPt) {
                const rot = ((now * 0.08) % 360).toFixed(1);
                const pulse = 1 + Math.sin(now * 0.012) * 0.12;
                this.reticleGroup.setAttribute(
                    'transform',
                    `translate(${toPt.x.toFixed(1)}, ${toPt.y.toFixed(1)}) rotate(${rot}) scale(${pulse.toFixed(3)})`,
                );
                this.reticleRing.setAttribute('stroke', theme.stroke);
                this.reticleCross.setAttribute('stroke', '#fde047');
                this.reticleGroup.setAttribute('opacity', (0.9 * fade).toFixed(2));
            } else {
                this.reticleGroup.setAttribute('opacity', '0');
            }
        } else {
            this.reticleGroup.setAttribute('opacity', '0');
        }
    }

    dispose(): void {
        if (this.disposed) return;
        this.disposed = true;
        if (this.rafId !== undefined) {
            cancelAnimationFrame(this.rafId);
            this.rafId = undefined;
        }
        if (typeof window !== 'undefined') {
            window.removeEventListener('pointerdown', this.onHumanPointerDown, true);
            window.removeEventListener('wheel', this.onHumanWheel, true);
            window.removeEventListener('keydown', this.onHumanKeyDown, true);
        }
        this.ripples.length = 0;
        this.rootEl?.remove();
        this.rootEl = undefined;
    }
}
