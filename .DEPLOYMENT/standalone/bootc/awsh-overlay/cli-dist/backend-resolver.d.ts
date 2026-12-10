/**
 * backend-resolver.ts — "just work" backend selection for AitherShell.
 *
 * The shell must NEVER be dead just because local Genesis/AitherOS is down. It
 * taps local services when they're up and transparently falls over to the public
 * cloud gateway (mcp.aitherium.com — raw /v1 inference + /mcp tools) when they're
 * not. This is the startup half; mid-turn failover lives in client.ts.
 *
 * Priority chain (only when the endpoint is NOT explicitly pinned and
 * AITHERSHELL_USE_ADK != '0'):
 *   1. ADK daemon (sovereign local agent)   (127.0.0.1:9001) — local-first, stateless
 *   2. Local Genesis / standalone node      (127.0.0.1:8001) — full stack, free, private
 *   3. Local model server (raw /v1)         llm_url if loopback, then MicroScheduler
 *                                           (https://127.0.0.1:8150/v1) — free, private
 *   4. Cloud gateway                        (mcp.aitherium.com) — always-on fallback
 *
 * An explicitly pinned endpoint (AITHER_API_URL / config file / --gateway) is
 * honored verbatim — we probe it for the banner but never override the user's
 * choice. AITHERSHELL_USE_ADK=0 disables the adk daemon preference (force genesis).
 */
import { type ShellConfig } from './config.js';
/** How long the resolver waits for a daemon IT just launched, and how often it looks.
 *  Pure, so the test can pin it. Measured 2026-09-19: a cold daemon binds in ~13 s
 *  once its boot no longer blocks on the gateway attach; 25 s covers a slow disk. The
 *  old 2 x 1 s wait was guaranteed to expire, so every cold start paid the probe AND
 *  landed on the cloud rung -- which then demanded a sign-in the owner never needed.
 *  2026-10-25: with the default agent's tool packs loading (aither identity), a cold
 *  daemon took ~95 s, so 25 s sent the first line after every restart to the cloud
 *  rung. 120 s covers it; the dots keep printing so the wait is never silent. */
export declare function bootWaitPlan(env?: NodeJS.ProcessEnv): {
    waitMs: number;
    pollMs: number;
};
/** The daemon launchers this box knows, best first. Pure: every path is an argument.
 *  ONE spec wins when it exists -- the hidden scheduled-task payload
 *  (`~/.aither/bin/hidden-tasks/AitherOS-AdkDaemon.cmd`: AITHER_OFFLINE=1, log redirect,
 *  runs from the canonical tree) is what the watchdog itself launches. Measured
 *  2026-09-19: this shell launched `awdk/adk-daemon-start.cmd` (a DIFFERENT env:
 *  --backend vllm, no log redirect, a visible console) while the watchdog launched the
 *  hidden one every tick -- three launchers fighting over :9001 with two configs. */
export declare function daemonStartCandidates(opts: {
    home: string;
    here: string;
    root: string;
    explicit: string;
}): {
    script: string;
    hidden: boolean;
}[];
export interface ResolvedBackend {
    /** Which rung of the chain we landed on. 'local-llm' = offline, raw inference against
     *  the machine's own model server; 'offline' = offline and nothing local answered (the
     *  cloud rung was refused, never tried). */
    chosen: 'pinned' | 'adk' | 'local' | 'local-llm' | 'offline' | 'cloud';
    /** The API base URL now in config. */
    url: string;
    /** True if we moved OFF the default local endpoint onto the cloud fallback. */
    switched: boolean;
    /** Whether the chosen endpoint answered a health probe. */
    reachable: boolean;
}
/** Does an OpenAI-compatible server at `llmUrl` (…/v1) list at least one model? */
export declare function probeModels(llmUrl: string, timeoutMs?: number): Promise<string | null>;
/** MicroScheduler's well-known loopback address: every AitherOS model call routes
 *  through it, and on a fleet host (awnix) it is the healthy local lane. https; its
 *  certificate chains to the AitherNet CA, which spineFetch (client.ts) verifies per
 *  request. Nothing here relaxes TLS for it. */
export declare const LOCAL_MICROSCHEDULER_URL = "https://127.0.0.1:8150/v1";
/** Loopback model servers worth one probe before the cloud rung, best first and without
 *  duplicates: the configured llm_url (only if loopback), then MicroScheduler. Pure.
 *  A configured spine in a dead spelling (http://localhost:8150/v1) becomes
 *  https://127.0.0.1:8150/v1: plain http hangs the TLS listener and localhost reaches
 *  ::1, which the spine refuses.
 *  AITHERSHELL_LOCAL_LLM=0 drops the MicroScheduler guess (the configured url stays). */
export declare function localModelCandidates(llmUrl: string | undefined, env?: NodeJS.ProcessEnv): string[];
/** Try each local model server; on the first that lists a model, move `config` onto
 *  raw inference against it. `setModel` adopts the listed id when none is configured
 *  (offline: the box's own server is the only authority on names); online, MicroScheduler
 *  routes the shell's default agent name itself, so the configured default stands. */
export declare function tryLocalModelServer(config: ShellConfig, opts: {
    setModel: boolean;
    probe?: (llmUrl: string) => Promise<string | null>;
}): Promise<ResolvedBackend | null>;
export interface DaemonProbe {
    url: string;
    up: boolean;
    tools: boolean;
}
/** Pick the daemon to talk to: the first healthy one whose platform tool lane is up
 *  (`gateway_mcp_connected`), else the first healthy one, else null. Pure.
 *  Measured 2026-11-16: ~/.aither/daemon.json had been overwritten by a second
 *  `adk.server --port 9177` with gateway_mcp_connected:false, while the watchdog's :9001
 *  had it true -- trusting the file first sent every turn to the daemon WITHOUT mail,
 *  fleet or Discord tools ("Unknown tool: fleet_status"). */
export declare function pickDaemon(rows: readonly DaemonProbe[]): string | null;
/** The healthiest local agent daemon, or null. client.ts calls this (via a dynamic
 *  import, the two modules import each other) when a REMOTE endpoint dies mid-turn. */
export declare function findLocalAgentDaemon(): Promise<string | null>;
/** Does a /health body describe the bare edge gateway (OpenAI /v1 only, no agent
 *  pipeline)? Same test client.ts detectBackend uses to pick the toolless path. Pure. */
export declare function isBareGatewayHealth(body: unknown): boolean;
/** May a remote pin be traded for the local agent daemon? Not when the user asked for a
 *  thin client (inference_mode raw / --gateway), disabled the daemon, or said keep it. Pure. */
export declare function shouldPreferLocalAgent(config: Pick<ShellConfig, 'inferenceMode' | 'offline'>, env: NodeJS.ProcessEnv): boolean;
/**
 * Resolve the best reachable backend and mutate `config` in place.
 *
 * Fast path: a healthy local endpoint returns after ONE probe, so the
 * common case adds negligible startup latency. If NOTHING answers we still
 * point at cloud — that's the honest state (offline box → the reachable-if-internet edge),
 * and it lets the REPL open and surface a real "sign in / check network" hint instead of
 * silently hammering a dead 127.0.0.1.
 *
 * The ADK daemon is preferred over Genesis (faster inference turnaround, sovereign),
 * but can be disabled with AITHERSHELL_USE_ADK=0.
 */
export declare function resolveBackend(config: ShellConfig): Promise<ResolvedBackend>;
