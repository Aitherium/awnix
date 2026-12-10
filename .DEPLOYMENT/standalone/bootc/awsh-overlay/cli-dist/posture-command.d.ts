/**
 * `/posture` (alias `/house`) and the status-bar `● Dark` segment -- the house posture and
 * the on-demand wake groups, from the terminal.
 *
 *   /posture                          posture + the three must-answer surfaces + every group
 *   /posture shop|after|game|dark|auto [--until 23:30|2h]   flip the house posture
 *   /posture wake <group>             bring a group (darkmatter, dgg, shop, vibe, ...) up
 *   /posture sleep <group>            park it now
 *   ... --json                        the raw tool answers
 *
 * Source of truth: the platform gateway's owner-only MCP tools `fleet_posture_status`,
 * `fleet_posture_set`, `fleet_group_status`, `fleet_group_wake`, `fleet_group_park`, asked on
 * the LOCAL gateway with the session bearer -- the same door and bearer as `/spend`
 * (spend-command.ts). The rules (owner only, closed word set, signed flip) live in the
 * gateway; this file only names the tools and prints their answers in Veil's words
 * (AitherVeil/src/lib/posture-client.ts). Not `/fleet`: `/fleet sleep` turns the VM off.
 *
 * The status bar never waits on the network: it reads ~/.aither/posture-cache.json and, when
 * that is older than a minute, refreshes it in the background for the next paint.
 */
export type PostureWord = 'shop' | 'after' | 'game' | 'dark' | 'auto';
/** Mirrors mcp_fleet_posture.WORDS / posture-client.ts POSTURE_WORDS, in card order. */
export declare const POSTURE_WORDS: readonly PostureWord[];
/** Exactly Veil's labels (posture-client.ts POSTURE_LABELS). */
export declare const POSTURE_LABELS: Readonly<Record<PostureWord, string>>;
export declare const SURFACE_NAMES: Readonly<Record<string, string>>;
/** Mirrors mcp_fleet_posture.UNTIL_RE. */
export declare const UNTIL_RE: RegExp;
export declare const POSTURE_CACHE_PATH: string;
export declare const REFRESH_EVERY_S = 60;
export declare const SLEEP_UNAVAILABLE = "sleep not available yet on this gateway";
/** Call one gateway tool, resolve its JSON payload (or `{error}`). */
export type ToolCaller = (name: string, args: Record<string, unknown>) => Promise<unknown>;
type Rec = Record<string, unknown>;
export interface HouseGroup {
    name: string;
    /** awake | waking | parked | failed | down | unknown */
    state: string;
    summary: string;
    idleS: number | null;
    etaS: number | null;
    idleParkMin: number | null;
    problem: string;
}
export interface HouseView {
    /** "Shop open" ... or "unknown" when the house did not answer. */
    label: string;
    surfaces: {
        name: string;
        label: string;
        up: boolean;
    }[];
    gpu: string;
    next: string;
    problem: string;
    groups: HouseGroup[];
    groupsProblem: string;
}
/** A label the tools gave, only when it is one of Veil's words; else "unknown". */
export declare function postureLabel(v: unknown): string;
/** Pure: a `fleet_posture_status` payload -> label, surfaces, gpu, next, problem. */
export declare function postureView(v: unknown): Omit<HouseView, 'groups' | 'groupsProblem'>;
/** Pure: one `fleet_group_status {name}` payload -> a row. */
export declare function groupRow(name: string, v: unknown, summary?: string): HouseGroup;
/** The `/posture` readout, plain lines. */
export declare function formatHouse(view: HouseView): string[];
/** True when the gateway says it has no such tool (fleet_group_park before it lands). */
export declare function isUnknownTool(v: unknown): boolean;
export declare const callGatewayTool: ToolCaller;
/** Posture + every group's status. Never throws. */
export declare function gatherHouse(call?: ToolCaller): Promise<{
    view: HouseView;
    raw: {
        posture: unknown;
        groups: unknown;
        each: Rec;
    };
}>;
export interface PostureCache {
    label: string | null;
    surfacesDown: string[];
    fetched_at: number | null;
    attempted_at: number | null;
    error: string | null;
    /** The house's next scheduled edge ("Shop open at 09:00"). Kept so the boot
     *  screen can say what is coming without a second gateway call — it used to be
     *  read, printed by /posture, and then thrown away by the cache. */
    next?: string | null;
}
export declare function readPostureCache(path?: string): PostureCache | null;
export declare function writePostureCache(cache: PostureCache, path?: string): void;
/** Status-bar text: '' (hide) unless a measured Veil label is cached and under an hour old.
 *
 *  `next` rides along when the cache carries one: the same row that says `● Dark` can
 *  also say what the house does next, and the boot screen needs it without a new call.
 *  Omitted (not `undefined`-valued) when unknown, so the segment stays deep-equal to
 *  the shape it had before for callers that compare it. */
export declare function segmentFromCache(cache: PostureCache | null, nowS?: number): {
    text: string;
    word: PostureWord | null;
    alert: boolean;
    next?: string;
};
export declare function cacheNeedsRefresh(cache: PostureCache | null, nowS?: number): boolean;
/** Record a posture answer (good or bad) in the cache; a failure keeps the last good label. */
export declare function recordPosture(payload: unknown, path?: string, nowS?: number): PostureCache;
export declare function refreshPostureCache(call?: ToolCaller, path?: string): Promise<PostureCache>;
/** Status-bar segment: reads the cache NOW, kicks a background refresh when stale. */
export declare function postureBarSegment(call?: ToolCaller, path?: string): {
    text: string;
    word: PostureWord | null;
    alert: boolean;
    next?: string;
};
export interface PostureDeps {
    call?: ToolCaller;
    print?: (line: string) => void;
    cachePath?: string | null;
}
export declare const POSTURE_USAGE = "usage: /posture [shop|after|game|dark|auto [--until 23:30|2h]] | wake <group> | sleep <group> [--json]";
export declare function runPostureCommand(args: string[], deps?: PostureDeps): Promise<number>;
export {};
