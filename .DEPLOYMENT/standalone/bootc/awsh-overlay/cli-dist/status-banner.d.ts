/**
 * status-banner.ts — Live fleet/backend status for the connect banner AND the
 * in-TUI welcome header.
 *
 * The boxed connect banner (main.ts `showBanner`) prints to the normal terminal
 * BEFORE the blessed alt-screen takes over, so inside the TUI it scrolls away and
 * the user is left with a bare "AitherShell · url" header. `gatherStatus()` +
 * `formatStatusLines()` let the TUI render the same live picture — services up,
 * which backend (local vs Genesis/cloud), and the orchestrator + reasoning models
 * actually loaded — right inside the output pane.
 *
 * The low-level probe/model helpers live here (rather than main.ts) so both the
 * connect banner and the TUI share one implementation.
 */
import { type SpawnLike } from './fleet-health.js';
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
import { type PostureWord } from './posture-command.js';
export interface WelcomeParams {
    host: string;
    user?: string;
    resumedMsg?: string;
    /** Active brain pack, if one was launched (`awsh <pack>`). */
    pack?: string;
    /** Human title from the pack manifest, when it carries one. */
    packTitle?: string;
}
/** The boot header: a letter-spaced gradient wordmark, a thin rule, and ONE compact
 *  subtitle. The full keymap lives under `?` — the boot screen stays quiet. */
export declare function formatWelcomeHeader(p: WelcomeParams): string[];
/** Probe a health endpoint, tolerating http↔https and a single cold-start miss. */
export declare function probeHealth(url: string, timeoutMs?: number): Promise<boolean>;
/** One container as `docker ps` sees it. `hostPort` is the PUBLISHED port — the only one
 *  reachable from the host, and routinely different from the container's own. */
export interface DiscoveredService {
    name: string;
    running: boolean;
    health?: 'healthy' | 'unhealthy' | 'starting';
    hostPort?: string;
}
/**
 * Parse `docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'`.
 *
 * Takes the PUBLISHED (left) side of `127.0.0.1:8490->8090/tcp`. Probing the right side is
 * what made the banner lie: `aitheros-node` publishes 8490->8090, was probed on :8090, and
 * therefore rendered DOWN forever while being perfectly healthy — a red row that trains you
 * to ignore the banner. Malformed rows yield a not-running entry rather than being dropped,
 * so a name that appears is never silently lost.
 */
export declare function parseDockerPs(text: string): Map<string, DiscoveredService>;
/**
 * Ask docker what is actually running here, or null when it cannot be asked.
 *
 * null is deliberately distinct from an empty map: "docker is not reachable" must fall back
 * to static ports, whereas "docker answered and listed nothing" really does mean no fleet.
 * Collapsing the two would blank the banner on any host without docker.
 */
export declare function discoverLocalServices(spawn?: SpawnLike): Map<string, DiscoveredService> | null;
/** The MCP gateway's health lives at its ROOT, not under the /mcp protocol path:
 *  https://mcp.aitherium.com/mcp/health is 401 (auth on the data plane) while
 *  /health is 200. Probing the former painted "1 down - run /doctor: MCP" on every
 *  owner launch (2026-11-16) for a gateway that was up. Pure. */
export declare function mcpHealthUrl(mcpUrl: string): string;
/**
 * True when running inside the awnix-hypr per-user desktop stack (4 systemd user units
 * on :10000-:10003, no Docker/Podman container fleet). Kept strict so non-awnix hosts
 * with local Genesis (:8001) and unreachable Docker still keep the legacy LOCAL_PROBES.
 */
export declare function isAwnixDesktop(config: Pick<ShellConfig, 'genesisUrl' | 'backendType' | 'requireAuth'>, live?: Map<string, DiscoveredService> | null, env?: NodeJS.ProcessEnv): boolean;
/** Build the 4 per-user desktop probes (Model, Agent, Harness, Hub) for awnix-hypr. */
export declare function desktopProbes(config: Pick<ShellConfig, 'genesisUrl'>, env?: NodeJS.ProcessEnv): {
    name: string;
    url: string;
}[];
/**
 * Build the health-probe set from the configured endpoints.
 *
 * Remote endpoints probe the public authenticated edges they actually use
 * (gateway/identity/mcp) instead of 127.0.0.1, which is unreachable from a real remote node.
 *
 * Locally, pass `live` from parseDockerPs to probe the ports this host ACTUALLY publishes.
 * Three cases, and the distinction between the last two is the point:
 *   - absent from docker  → not deployed here, omit (a permanently-red row teaches nothing)
 *   - present but EXITED  → keep on its static port so it renders RED (that IS the signal)
 *   - running, no publish → unreachable from the host by design, omit
 * `live = null` (docker unreachable) falls back to static ports for everything.
 */
export declare function buildProbes(config: ShellConfig, live?: Map<string, DiscoveredService> | null): {
    name: string;
    url: string;
}[];
/** Pick the model the orchestrator path is actually serving + where, from the
 *  MicroScheduler /llm/backends/snapshot. Prefers the local orchestrator vLLM
 *  and the tuned LoRA (the live default), so the banner names the real model. */
export declare function pickServingModel(backends: Record<string, any>): {
    model: string;
    where: string;
} | null;
/** One model backend the fleet is serving (deduped by role). */
export interface ModelEntry {
    role: string;
    model: string;
    where: string;
    healthy: boolean;
}
export interface StatusInfo {
    genesisHost: string;
    online: boolean;
    backendType: string;
    backendName: string;
    health?: string;
    version?: string;
    services?: number;
    agents?: number;
    serviceLines: {
        name: string;
        up: boolean;
        port?: string;
    }[];
    models: ModelEntry[];
    orchestratorModel?: string;
    reasoningModel?: string;
    profile?: string;
    isLocal?: boolean;
    serving?: string;
    poolFree?: number;
    poolTotal?: number;
    /** Pending CRITICAL human-actionable cards from ActionHub, newest first.
     *
     * Deliberately a COUNT plus a couple of titles, never the list. Measured
     * 2026-07-30 the inbox held 18,087 pending cards (3,118 critical); rendering
     * that into a terminal banner would reproduce the landfill in the one place
     * the operator actually looks. */
    criticalActions?: {
        total: number;
        titles: string[];
    };
    /** Cloud LLM spend, `$X.XX/24h` (+ `ds $B low`), from ~/.aither/spend-cache.json.
     *  Absent when nothing was ever measured — never a zero nobody measured. */
    spend?: {
        text: string;
        low: boolean;
    };
    /** The house posture in Veil's words (`Dark`, `Shop open`, ...), from
     *  ~/.aither/posture-cache.json. Absent when nothing was measured in the last hour.
     *  `next` is the house's next scheduled edge ("Shop open at 09:00"); it rides the
     *  same cache read, so restating it costs nothing. */
    posture?: {
        text: string;
        word: PostureWord | null;
        alert: boolean;
        next?: string;
    };
}
/** Reduce the raw MS backend snapshot to one entry per role (the real model topology). */
export declare function modelsFromSnapshot(backends: Record<string, any>): ModelEntry[];
/** Gather a full live status snapshot. Every sub-fetch degrades to null/empty —
 *  never throws — so a partial fleet still produces a useful banner. */
export declare function gatherStatus(client: GenesisClient, config: ShellConfig): Promise<StatusInfo>;
/** One clickable segment of the persistent status bar. `text` carries ANSI colour;
 *  `plain` is the same content with no escapes, used for click hit-testing + width. */
export interface BarSegment {
    key: string;
    text: string;
    plain: string;
}
/** Compact, single-line segments for the PERSISTENT clickable status bar. This is
 *  the whole fleet picture in one row — no scrolling, no bleeding into the chat. Each
 *  segment has an action key the TUI wires to a click (node/models/fabric → detail
 *  popup, portrait → toggle Aither). */
export declare function formatStatusBar(info: StatusInfo): BarSegment[];
/** The full FLEET STATUS readout (rendered in the click-to-open viewer): the node
 *  header, EVERY model backend grouped by role + location, and EVERY probed service
 *  endpoint with its port + health. This is the "see all the endpoints" view. */
export declare function formatStatusLines(info: StatusInfo): string[];
