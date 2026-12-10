/**
 * AitherShell HTTP + SSE client.
 * Pure Node.js — no browser APIs, no React.
 *
 * Works against any AitherOS-compatible backend:
 *   - Genesis (full AitherOS stack)
 *   - ADK server (standalone agent via the `adk-serve` console script)
 *   - Any server implementing /chat/stream SSE protocol
 *
 * Chat routing is handled by the backend's /chat/stream endpoint.
 * This client is a thin SSE consumer — no trivial intercept,
 * no fallback chains, no Veil dependency.
 */
import type { BackendType } from './config.js';
/** Every AitherOS model call routes through the spine. HTTPS only, on the IPv4 loopback:
 *  `localhost` resolves to ::1 first on Windows and the spine refuses there (~2 s lost per
 *  call), and plain http:// into a TLS listener hangs until the socket closes -- the old
 *  candidate list (https on localhost, then plain http, both on port 8150) was one slow refusal
 *  and one hang. */
export declare const SPINE_URL = "https://127.0.0.1:8150";
/** Who the spine sees: a person at the desk. Its "desk" prefix is one of the
 *  interactive sources the spine keeps reserved slots for. */
export declare const SPINE_SOURCE = "desk:awsh";
/** The spine origin: AITHER_LLM_URL when it is an https URL (a remote fleet spine), with a
 *  loopback name pinned to 127.0.0.1; otherwise SPINE_URL. A plain http:// value is never
 *  dialled -- it is the hang this replaces. Any trailing /v1 is dropped. */
export declare function spineBaseUrl(env?: NodeJS.ProcessEnv): string;
/** Does `url` address the spine (any spelling of loopback :8150, or the configured origin)? */
export declare function isSpineUrl(url: string, env?: NodeJS.ProcessEnv): boolean;
/** `url` with a dead spine spelling (http://, localhost, ::1) moved onto the spine origin.
 *  Path and query are kept; a URL that is not the spine is returned unchanged. */
export declare function normalizeSpineUrl(url: string, env?: NodeJS.ProcessEnv): string;
/** Where the AitherNet CA may be, best first. Pure: every root is an argument. */
export declare function spineCaCandidates(opts?: {
    env?: NodeJS.ProcessEnv;
    home?: string;
    here?: string;
}): string[];
/** Every readable CA PEM among the candidates (de-duplicated), or [] when there is none.
 *  All of them are trusted together: an older copy in ~/.aither/tls must not stop a
 *  current repo CA from validating. */
export declare function loadSpineCa(candidates?: string[]): string[];
export interface SpineInit {
    method?: string;
    headers?: Record<string, string>;
    body?: string;
    signal?: AbortSignal;
}
/**
 * fetch() for the spine, verified against the AitherNet CA. Returns a standard Response
 * (streaming body included), so callers read it exactly like fetch's.
 *
 * Node's global fetch cannot take a CA per request, and NODE_EXTRA_CA_CERTS is read once
 * at process start (main.ts sets it too late to matter), so spine calls only ever worked
 * because main.ts relaxed TLS process-wide for loopback. This verifies instead:
 * rejectUnauthorized is explicit, so NODE_TLS_REJECT_UNAUTHORIZED=0 cannot weaken it, and
 * with no CA on disk it refuses rather than dialling unverified.
 */
export declare function spineFetch(url: string, init?: SpineInit, ca?: string[]): Promise<Response>;
/** What to tell the user when an opt-in direct provider refuses. Never "buy/export a key":
 *  measured 2026-11-12 the DeepSeek account answers 402 Payment Required, and the local
 *  stack (spine -> Bonsai, gemma4, DeepSeek-V4 on the DGX) is the default that works. */
export declare function providerRefusal(name: string, status: number): string;
/**
 * Re-yield `inner`, and while no answer has arrived, ask `probe` every `everyMs` (first
 * after `firstMs`) and yield what it says as a `status` event (phase `spine_queue`).
 * The renderer shows a status message in its spinner, the omnibox in its ticker, so a
 * turn queued behind a full lane says "queued on llamacpp_local (2 of 3)" instead of
 * sitting silent for two minutes. A probe that fails or repeats itself yields nothing.
 */
export declare function withSpineProgress(inner: AsyncGenerator<SSEEvent>, probe: () => Promise<string | null>, opts?: {
    firstMs?: number;
    everyMs?: number;
}): AsyncGenerator<SSEEvent>;
/**
 * Every loopback address a client dialling `host` may actually reach, else [] (not
 * loopback). `localhost` is BOTH loopbacks: resolvers try ::1 and 127.0.0.1, and
 * glibc/systemd-resolved answer any `*.localhost` name the same way (RFC 6761). The
 * unspecified addresses dial this machine too: Linux connects 0.0.0.0 to 127.0.0.1
 * and :: to ::1.
 */
export declare function connectTargets(host: string): string[];
/**
 * The uid of EVERY LISTEN socket on `port` that could take a connection to one of
 * `targets` -- bound to the target itself or to a wildcard (0.0.0.0, ::) -- from tcp
 * and tcp6, IPv4-mapped rows included. [] = no such listener; null = the table could
 * not be read (not Linux).
 */
export declare function listenerUids(port: number, targets: string[], procNet?: string): number[] | null;
/** The header an awdk agent daemon reads its owner's local credential from. */
export declare const LOCAL_TOKEN_HEADER = "X-Aither-Local-Token";
/**
 * The owner's local credential for an awdk daemon on THIS machine -- ONLY when
 * `baseUrl` is loopback, so it can never be sent off the box.
 *
 * awdk's daemon (adk/local_auth.py) mints ~/.aither/daemon-token (0600) and, on an
 * offline box, refuses every caller that cannot present it: "loopback" names a
 * machine, not a person, and any local user's process could otherwise drive the
 * owner's agent. Reading the file proves we run as the owner.
 *
 * A loopback port is first-come: another account can bind it while our daemon is
 * down, or bind the OTHER loopback (`localhost` reaches 127.0.0.1 and ::1). Where the
 * kernel says who listens, EVERY reachable listener must be ours, and no listener at
 * all withholds too. Where it cannot say (not Linux), the loopback rule alone applies.
 */
export declare function localDaemonToken(baseUrl: string, home?: string, procNet?: string, uid?: number | null): string | null;
export interface SSEEvent {
    type: string;
    data: Record<string, any>;
}
export interface ClarificationResponse {
    plan_id: string;
    gate_id: string;
    answers: Record<string, string> | string;
}
export interface StreamChatOpts {
    agent?: string;
    /** All @mentioned agents (for group-chat fan-out). */
    mentions?: string[];
    sessionId?: string;
    model?: string;
    signal?: AbortSignal;
    /** LLM scheduling priority: 'user' (foreground), 'background', 'batch'. */
    priority?: 'user' | 'background' | 'batch';
    /** Auto-populated when answering a pending clarification gate. */
    clarificationResponse?: ClarificationResponse;
    /** Previous session context for RLM continuity. */
    sessionContext?: {
        summary: string;
        tools_used: string[];
        model: string;
        errors: string[];
    };
    /** Effort level 1-10 for routing (higher = deeper reasoning / quality). */
    effort?: number;
    /** Safety level override: 'unrestricted' | 'casual' | 'professional'. */
    safetyLevel?: string;
    /** Private mode — hides prompt from logging/training. */
    privateMode?: boolean;
    /** Base64 data URL image attachments for vision analysis. */
    attachments?: string[];
    /** Max effort cap (prevents agentic upgrade at 7+). undefined = uncapped. */
    maxEffort?: number;
    /** Extra SYSTEM content for this turn (a pack prompt, the shell's live
     *  situation block). Appended AFTER the backend's own system prompt so the
     *  stable prefix stays cacheable. */
    systemAdditions?: string[];
    /** Set true to send this turn WITHOUT the shell situation block (tests,
     *  or a caller that already supplied its own). Default: attached. */
    noSituation?: boolean;
    /** Skip the platform grounding block (grounding.ts). */
    noGrounding?: boolean;
    /** Ask the backend to reason before answering (`metadata.enable_thinking`).
     *  The MicroScheduler honours it; a backend that does not simply ignores it. */
    thinking?: boolean;
    /** Model to retry with ONCE when the gateway refuses `model` (400 unknown on
     *  an older gateway, 403 below its tier). Not used on any other failure. */
    fallbackModel?: string;
    /** Explicit LLM role for provider selection: orchestrator (fast/cheap),
     *  reasoning (slow/expensive), perception (vision/multimodal). When set,
     *  uses the role-specific provider config if available. */
    role?: 'orchestrator' | 'reasoning' | 'perception';
    /** Maximum completion tokens (defaults to 4096 with 2048 floor for chat). */
    maxTokens?: number;
    /** Internal guard: prevents infinite 503 -> local-model fallback recursion. */
    _local503FallbackTried?: boolean;
}
export interface BackendInfo {
    type: BackendType;
    name: string;
    version?: string;
    agent?: string;
    llmBackend?: string;
    generationReady?: boolean;
    slotsAvailable?: number;
    services?: number;
    agents?: number;
    /** Backend serves the genesis-compatible agent pipeline at /chat/stream
     *  (ADK daemon does; the edge gateway — also typed 'adk' — does not). */
    hasAgentStream?: boolean;
}
/** OpenAI chat content part (text or image). */
export type ContentPart = {
    type: 'text';
    text: string;
} | {
    type: 'image_url';
    image_url: {
        url: string;
    };
};
/** The gateway route that reads images. */
export declare const VISION_MODEL = "aither-vision";
/** A user message's content: plain text, or text plus one image part per data URL. */
export declare function userContent(message: string, attachments?: string[]): string | ContentPart[];
export declare class GenesisClient {
    baseUrl: string;
    private _authToken;
    private _tenantId;
    private _userId;
    private _backend;
    constructor(baseUrl: string);
    /** Repoint the client (e.g. when --gateway changes the endpoint after
     *  construction). Clears the cached backend so the next call re-detects. */
    setBaseUrl(url: string): void;
    /** Mid-session failover: when a call to a LOCAL/loopback backend fails to
     *  connect, repoint config + client at the public cloud gateway (raw /v1) so
     *  the turn can complete. Returns true if it switched. Guards against loops
     *  (pinned endpoint, already-failed-over, or a non-local base) so it fires at
     *  most once and never against an explicit user choice. */
    private _tryCloudFailover;
    /** Mid-session LOCAL failover: the mirror of _tryCloudFailover. When a call to a
     *  REMOTE endpoint fails to connect (the internet is down, measured 2026-11-17: a
     *  crash reboot left the NIC without DHCP and every turn died "fetch failed" against
     *  mcp.aitherium.com while the local agent daemon :9001 was healthy), repoint at the
     *  local daemon and finish the turn there. Fires at most once per session; never for a
     *  direct provider, raw mode or AWSH_HONOR_REMOTE_PIN=1. */
    private _localFailoverDone;
    private _tryLocalFailover;
    /** Mid-turn HTTP 503 fallback to a healthy loopback model server (`127.0.0.1:10000/v1`,
     *  `AITHER_LLM_URL`, or MicroScheduler `:8150`). Only runs when `offline` is `false`
     *  (air-gapped offline failures stay explicit), no direct provider is active, and
     *  `AWSH_HONOR_REMOTE_PIN` is not `1`. Never loops back onto `failedUrl`. */
    private _tryLocalModelFallback;
    /** Probe the backend and detect its type (Genesis vs ADK vs unknown). */
    detectBackend(): Promise<BackendInfo>;
    /** Get cached backend info (call detectBackend first). */
    get backend(): BackendInfo | null;
    /** Set auth token for all subsequent requests. */
    setAuthToken(token: string | null, tenantId?: string | null, userId?: string | null): void;
    /** Build auth headers for requests. */
    private authHeaders;
    /** Expose auth headers (including X-Aither-Local-Token) for sibling listeners. */
    getAuthHeaders(): Record<string, string>;
    streamChat(message: string, opts?: StreamChatOpts): AsyncGenerator<SSEEvent>;
    /** The spine's queue, as one line for this shell's turn ("queued on llamacpp_local
     *  (2 of 3)"), or null when it cannot say. Never throws. */
    spineProgressLine(mine: {
        source?: string;
        model?: string;
    }): Promise<string | null>;
    private _streamChatInner;
    steer(sessionId: string, message: string, action?: 'append' | 'cancel'): Promise<{
        ok: boolean;
        error?: string;
    }>;
    chat(message: string, opts?: {
        agent?: string;
        sessionId?: string;
    }): Promise<any>;
    getStatus(): Promise<any>;
    getServices(): Promise<any>;
    getAgents(): Promise<any>;
    forgeDispatch(task: string, opts?: {
        agent?: string;
        effort?: number;
    }): Promise<any>;
    getLogs(limit?: number, level?: string, service?: string): Promise<any>;
    /**
     * Action inbox — pending escalations awaiting a human.
     *
     * Both call sites (`/actions` in commands.ts, the status banner) already
     * `.catch(() => null)` and render "needs the Genesis backend" on null, so a
     * missing endpoint degrades visibly rather than throwing. `get()` is correct
     * here for the same reason: null means "no inbox available", and the callers
     * say so out loud instead of printing an empty list.
     *
     * This method was CALLED by both sites but never declared — two TS2339
     * errors that failed the typecheck and blocked a clean release build.
     */
    getActions(limit?: number, status?: string, priority?: string): Promise<any>;
    /** List all expeditions (unified chat jobs, promoted jobs, real expeditions). */
    listExpeditions(): Promise<any>;
    /** Get expedition status summary. */
    getExpeditionStatus(id: string): Promise<any>;
    /** Get expedition tasks. */
    getExpeditionTasks(id: string): Promise<any>;
    /** Steer an expedition with a message (append or hint). */
    steerExpedition(id: string, message: string, action?: 'append' | 'hint'): Promise<any>;
    /** Stream SSE events from an expedition. */
    streamExpeditionEvents(id: string): AsyncGenerator<SSEEvent>;
    /** GET a JSON document from the spine (https://127.0.0.1:8150 + the AitherNet CA), or
     *  null. ONE address: the old list also tried https://localhost (::1, refused) and
     *  http:// (hangs the TLS listener), so a down spine cost every caller ~2 x timeout. */
    private _spineJson;
    getLLMStatus(): Promise<any>;
    /** O(1) cached snapshot of which LLM backends are up and what models they
     *  serve (no live inference) — used for the banner's "model @ where" line. */
    getBackendSnapshot(): Promise<any>;
    /** Warm the orchestrator model with a tiny non-thinking generation so the
     *  first REAL turn isn't cold (the cold model intermittently streams zero
     *  tokens → the eager first pass falls through to the slow grounded path).
     *  Returns the model id + round-trip ms, or null on failure (never throws). */
    warmupModel(model: string): Promise<{
        model: string;
        ms: number;
    } | null>;
    getGpuStatus(): Promise<{
        zone: string;
        active: boolean;
    } | null>;
    getLLMModels(): Promise<any>;
    private parseErrorResponse;
    getDetailed(path: string): Promise<any>;
    postDetailed(path: string, body?: Record<string, any>): Promise<any>;
    /** A request with an explicit method and timeout that PRESERVES the error shape
     *  ({error, status}; status 0 = never reached a server). For control-plane calls
     *  (`aither ops`) whose server side may take longer than getDetailed's 5 s. */
    requestDetailed(method: 'GET' | 'POST', path: string, body?: Record<string, any>, timeoutMs?: number): Promise<any>;
    get(path: string): Promise<any>;
    post(path: string, body?: Record<string, any>): Promise<any>;
    put(path: string, body?: Record<string, any>): Promise<any>;
    patch(path: string, body?: Record<string, any>): Promise<any>;
    delete(path: string): Promise<any>;
    /**
     * Read SSE stream from a fetch Response.
     * Mirrors shell-core's parseSSEChunk / createSSEReader.
     */
    private readSSE;
    private parseBlock;
    /** Stream chat from an OpenAI-compatible backend, translated to native SSEEvents.
     *  optionalRoleProvider: when set, use this provider instead of the default config.provider.
     *  This is used for per-role routing (orchestrator, reasoning, perception). */
    private _streamOpenAI;
    /** Parse an OpenAI delta SSE stream into native token/complete events. */
    private _readOpenAISSE;
}
