import { type AuthUser } from './auth.js';
export type BackendType = 'genesis' | 'adk' | 'unknown';
/**
 * Inference routing mode:
 *   'auto'    — Genesis /chat/stream when reachable (full agentic pipeline:
 *               tools, memory, effort), else the gateway's raw /v1/chat/completions.
 *   'genesis' — always the Genesis-orchestrated pipeline.
 *   'raw'     — always raw model inference (bypass Genesis; hit the gateway's
 *               OpenAI-compatible /v1/chat/completions → MicroScheduler/vLLM).
 *               This is the portable path: works on any endpoint with internet +
 *               an aither_sk_live_* key, no local Genesis required.
 */
export type InferenceMode = 'auto' | 'genesis' | 'raw';
/**
 * A direct OpenAI-compatible provider the shell talks to WITHOUT the AitherOS
 * pipeline — e.g. DeepSeek. When set, inference goes straight to `llmUrl` with
 * `model`, authenticated by THIS provider's key (not the AitherOS token). This is
 * what makes `--deepseek` / `/deepseek` work standalone with just an API key, no
 * fleet required. Keys come from env (never hardcoded — secret-safety rule).
 */
export interface ProviderOverride {
    /** Display id, e.g. 'deepseek'. */
    name: string;
    /** OpenAI-compatible base, e.g. https://api.deepseek.com/v1. */
    llmUrl: string;
    /** Model id, e.g. deepseek-chat (flash) or deepseek-reasoner. */
    model: string;
    /** Bearer API key for THIS provider (from env/vault). Absent → 401 w/ guidance. */
    apiKey?: string;
}
/** Build the DeepSeek provider override. `variant`: 'flash'|'chat' → deepseek-chat
 *  (fast V3), 'reasoner'|'r1' → deepseek-reasoner (R1); anything else is used as a
 *  literal model id. Key from DEEPSEEK_API_KEY / AITHER_DEEPSEEK_API_KEY. */
export declare function deepseekProvider(variant?: string): ProviderOverride;
/** Build the Moonshot Kimi provider override. `variant`: 'k3'|'max'|'' → kimi-k3
 *  (launch model, OpenAI-compatible); anything else is used as a literal model id.
 *  Key from MOONSHOT_API_KEY / KIMI_API_KEY / AITHER_MOONSHOT_API_KEY. */
export declare function kimiProvider(variant?: string): ProviderOverride;
export interface ShellConfig {
    genesisUrl: string;
    defaultAgent: string;
    sessionId: string;
    historyFile: string;
    model?: string;
    identityUrl: string;
    /** Name of the brain pack loaded via `awsh <pack>`, if any. */
    packName?: string;
    /** Absolute path to that pack's manifest. Carried so the REPL can find the
     *  repo root WITHOUT process.cwd(): the shell is normally launched from the
     *  user's home directory, and a pack's app_script is resolved relative to
     *  the root -- so a wrong root reads as 'the app script is missing'. */
    packManifest?: string;
    /** True when that pack declares an app (app_script). The shell offers /gui
     *  only then -- a command for a capability the pack does not have sends the
     *  user somewhere that will tell them nothing exists. Derived from the
     *  manifest so a new pack needs no shell change. */
    packDeclaresApp?: boolean;
    /** The pack's app_secret_file, when it declares one. Presence is what
     *  makes /password available -- a password command for a pack with no
     *  password can only tell the user nothing exists. */
    packSecretFile?: string;
    /** Commands the launched pack contributes, verbatim from its manifest.
     *  Empty for a pack that declares none, which is all 82 of them today. */
    packCommands?: {
        name: string;
        description?: string;
        run?: string;
        url?: string;
    }[];
    /** That pack's system prompt, sent as the first system message. */
    packPrompt?: string;
    /** Human title from the pack manifest, shown as the shell's wordmark. */
    packTitle?: string;
    /** The pack's `identity:` — sent as `persona` on the genesis path, which
     *  selects a configured agent server-side rather than prompting for one. */
    packIdentity?: string;
    /** MCP gateway base URL (mcp.aitherium.com on remote endpoints). */
    mcpUrl: string;
    /** Inference routing — Genesis-orchestrated vs raw model (default 'auto'). */
    inferenceMode: InferenceMode;
    /** Raw-mode LLM endpoint (the gateway's /v1, or MicroScheduler). Falls back
     *  to genesisUrl/AITHER_LLM_URL when unset. */
    llmUrl: string;
    /** When true, no silent root — a real device-flow login is required. */
    requireAuth: boolean;
    authToken: string | null;
    authUser: AuthUser | null;
    /** Detected backend type — set after first health probe. */
    backendType: BackendType;
    /** Backend display name (e.g. agent name from ADK, "Genesis" for full stack). */
    backendName: string;
    /** CLI-level overrides (--will, --effort, --safety, --private, --image). */
    effort?: number;
    safetyLevel?: string;
    privateMode?: boolean;
    /** Base64 data URL image attachments from --image flag. */
    imageAttachments?: string[];
    /** Resume: session id to continue (set by --continue/--resume/--session). */
    resumeSessionId?: string;
    /** True when the session was resumed. */
    resumed?: boolean;
    /** Headless print mode (-p/--print): one-shot, scriptable. */
    printMode?: boolean;
    /** Headless output format. */
    outputFormat?: 'text' | 'json' | 'stream-json';
    /** True when the endpoint was chosen EXPLICITLY (env var, config file, or
     *  --gateway). Pinned endpoints are honored as-is; only the unpinned DEFAULT
     *  (local Genesis) is eligible for automatic cloud failover. */
    endpointPinned?: boolean;
    /** Set once the resolver has auto-failed-over from a dead local backend to the
     *  public cloud gateway. Drives the non-blocking "using cloud" announce and
     *  lets mid-session failover avoid re-switching in a loop. */
    autoFailover?: boolean;
    /** Set by the resolver when it LAUNCHED the local agent daemon and gave up waiting
     *  for it to bind. Mirrored into the module-level note below so the client, which
     *  never sees this object, can name the booting daemon on a later cloud 401. */
    localDaemonBooting?: LocalDaemonBooting;
    /** Direct provider override (DeepSeek, etc). When set, inference bypasses the
     *  AitherOS pipeline entirely and hits this provider with its own key. */
    provider?: ProviderOverride;
    /** Per-role model/API overrides: orchestrator (fast), reasoning (slow/expensive),
     *  perception (vision/multimodal). When a role-specific provider is configured,
     *  inference for that role uses its llmUrl/model/apiKey instead of the default. */
    providers?: Partial<Record<'orchestrator' | 'reasoning' | 'perception', ProviderOverride>>;
    /** Offline (config `offline: true` or AITHER_OFFLINE=1): no cloud rung at startup and
     *  no mid-turn cloud failover. An air-gapped box must fail loudly, never dial out. */
    offline?: boolean;
    /** Set when a cloud fallback was REFUSED because the shell is offline: the url it
     *  would have used. Lets the banner and the doctor say so instead of going quiet. */
    cloudRefused?: string;
}
/** The always-on public edge the shell fails over to when no local backend is
 *  reachable. This MUST be the host that actually serves OpenAI-compatible
 *  inference at /v1/chat/completions — verified live: gateway.aitherium.com
 *  (service "aitheros-gateway") answers with 401 unauthenticated (real route),
 *  whereas mcp.aitherium.com is a coming-soon placeholder whose /v1 returns an
 *  HTML page → the shell would silently render "(no response)". Override with
 *  AITHER_CLOUD_URL. */
/**
 * The agent this shell asks when nothing else names one.
 *
 * Deliberately ONE occurrence, and overridable: the default is a serving name on
 * the fleet this CLI ships against, so every extra literal is both a place to
 * drift and a platform detail repeated into a published artifact. Point it
 * elsewhere with $AWSH_DEFAULT_AGENT.
 */
export declare const DEFAULT_AGENT: string;
export declare const CLOUD_URL: string;
/** Public identity/device-login edge (SecurityCore). When failover lands on cloud
 *  because local is down, /login MUST NOT target the dead local identity service
 *  (127.0.0.1:8115) — repoint it here. Verified live: idp.aitherium.com/health →
 *  SecurityCore 200; device flow is /auth/device/code. Override AITHER_IDENTITY_URL. */
export declare const CLOUD_IDENTITY_URL: string;
/** Resolve a per-role provider from fileConfig keys + environment variables.
 *  Role-specific config keys: {role}_url, {role}_model, {role}_key_env (names an env var).
 *  Env overrides: AITHER_{ROLE}_URL, AITHER_{ROLE}_MODEL, AITHER_{ROLE}_KEY.
 *  Returns undefined if the role is unconfigured. */
export declare function roleProvider(role: 'orchestrator' | 'reasoning' | 'perception', fileConfig: Record<string, string>): ProviderOverride | undefined;
/** Repoint a config at the public cloud gateway (raw inference + MCP tools). Used
 *  by the startup resolver AND by mid-session failover in the client. Idempotent;
 *  never forces a blocking login (sets `autoFailover` so the caller can announce
 *  and offer /login instead). Explicit mcp/llm URLs are preserved. */
export declare function applyCloudFallback(config: ShellConfig, url?: string): void;
export declare function loadConfig(): ShellConfig;
export declare function setActiveConfig(config: ShellConfig): void;
export declare function getActiveConfig(): ShellConfig | null;
export interface LocalDaemonBooting {
    url: string;
    since: number;
}
export declare function noteLocalDaemonBooting(note: LocalDaemonBooting | undefined): void;
export declare function localDaemonBootingNote(): LocalDaemonBooting | undefined;
/** The message for a cloud 401. Pure so the test can pin both branches. */
export declare function cloudSignInHint(booting?: LocalDaemonBooting, now?: number): string;
