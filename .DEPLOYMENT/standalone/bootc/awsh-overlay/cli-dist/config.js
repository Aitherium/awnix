import { join } from 'node:path';
import { homedir } from 'node:os';
import { randomUUID } from 'node:crypto';
import { reconcileTlsForEndpoint } from './tls-trust.js';
import { getActiveToken, getActiveUser, ensureRootProfile, isRootProvisioningAllowed } from './auth.js';
import { isOffline, loadLayeredConfig } from './offline.js';
/** Build the DeepSeek provider override. `variant`: 'flash'|'chat' → deepseek-chat
 *  (fast V3), 'reasoner'|'r1' → deepseek-reasoner (R1); anything else is used as a
 *  literal model id. Key from DEEPSEEK_API_KEY / AITHER_DEEPSEEK_API_KEY. */
export function deepseekProvider(variant) {
    const v = (variant || 'flash').toLowerCase();
    const model = v === 'reasoner' || v === 'r1' ? 'deepseek-reasoner'
        : v === 'flash' || v === 'chat' || v === 'v3' || v === '' ? 'deepseek-chat'
            : variant; // explicit model id passthrough
    return {
        name: 'deepseek',
        llmUrl: (process.env.DEEPSEEK_BASE_URL || 'https://api.deepseek.com/v1').replace(/\/+$/, ''),
        model,
        apiKey: process.env.DEEPSEEK_API_KEY || process.env.AITHER_DEEPSEEK_API_KEY || undefined,
    };
}
/** Build the Moonshot Kimi provider override. `variant`: 'k3'|'max'|'' → kimi-k3
 *  (launch model, OpenAI-compatible); anything else is used as a literal model id.
 *  Key from MOONSHOT_API_KEY / KIMI_API_KEY / AITHER_MOONSHOT_API_KEY. */
export function kimiProvider(variant) {
    const v = (variant || 'k3').toLowerCase();
    const model = v === 'k3' || v === 'max' || v === 'kimi' || v === '' ? 'kimi-k3'
        : variant; // explicit model id passthrough
    return {
        name: 'kimi',
        llmUrl: (process.env.MOONSHOT_BASE_URL || 'https://api.moonshot.ai/v1').replace(/\/+$/, ''),
        model,
        apiKey: process.env.MOONSHOT_API_KEY || process.env.KIMI_API_KEY
            || process.env.AITHER_MOONSHOT_API_KEY || undefined,
    };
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
export const DEFAULT_AGENT = process.env.AWSH_DEFAULT_AGENT || 'aither-orchestrator';
export const CLOUD_URL = (process.env.AITHER_CLOUD_URL || 'https://gateway.aitherium.com')
    .replace(/\/+$/, '');
/** Public MCP tool gateway (separate edge from inference). Not required for chat;
 *  the command registry degrades to the bundled commands.json when it's absent.
 *  Override with AITHER_CLOUD_MCP_URL. */
const CLOUD_MCP_URL = (process.env.AITHER_CLOUD_MCP_URL || `${CLOUD_URL}/mcp`).replace(/\/+$/, '');
/** Public identity/device-login edge (SecurityCore). When failover lands on cloud
 *  because local is down, /login MUST NOT target the dead local identity service
 *  (127.0.0.1:8115) — repoint it here. Verified live: idp.aitherium.com/health →
 *  SecurityCore 200; device flow is /auth/device/code. Override AITHER_IDENTITY_URL. */
export const CLOUD_IDENTITY_URL = (process.env.AITHER_CLOUD_IDENTITY_URL || 'https://idp.aitherium.com')
    .replace(/\/+$/, '');
/** True if a URL is loopback/private (still the local default, safe to repoint). */
function isLoopback(url) {
    try {
        const h = new URL(url).hostname;
        return h === 'localhost' || h === '127.0.0.1' || h === '::1' ||
            /^10\./.test(h) || /^192\.168\./.test(h) ||
            /^172\.(1[6-9]|2\d|3[01])\./.test(h) ||
            h.endsWith('.local') || h.endsWith('.internal');
    }
    catch {
        return false;
    }
}
/** Resolve a per-role provider from fileConfig keys + environment variables.
 *  Role-specific config keys: {role}_url, {role}_model, {role}_key_env (names an env var).
 *  Env overrides: AITHER_{ROLE}_URL, AITHER_{ROLE}_MODEL, AITHER_{ROLE}_KEY.
 *  Returns undefined if the role is unconfigured. */
export function roleProvider(role, fileConfig) {
    const upper = role.toUpperCase();
    // Flat keys from shell.yaml: orchestrator_url, orchestrator_model, orchestrator_key_env
    const fileUrl = fileConfig[`${role}_url`];
    const fileModel = fileConfig[`${role}_model`];
    const fileKeyEnv = fileConfig[`${role}_key_env`];
    // Env var overrides: AITHER_ORCHESTRATOR_URL, AITHER_ORCHESTRATOR_MODEL, AITHER_ORCHESTRATOR_KEY
    const envUrl = process.env[`AITHER_${upper}_URL`];
    const envModel = process.env[`AITHER_${upper}_MODEL`];
    const envKey = process.env[`AITHER_${upper}_KEY`];
    const envKeyEnv = process.env[`AITHER_${upper}_KEY_ENV`];
    const url = envUrl || fileUrl;
    const model = envModel || fileModel;
    const keyEnvName = envKeyEnv || fileKeyEnv;
    // Must have at least url + model to be valid
    if (!url || !model)
        return undefined;
    // Resolve the API key: if keyEnvName is set, look it up; otherwise empty
    const apiKey = keyEnvName ? process.env[keyEnvName] : envKey;
    return {
        name: role,
        llmUrl: url.replace(/\/+$/, ''),
        model,
        apiKey,
    };
}
/** Repoint a config at the public cloud gateway (raw inference + MCP tools). Used
 *  by the startup resolver AND by mid-session failover in the client. Idempotent;
 *  never forces a blocking login (sets `autoFailover` so the caller can announce
 *  and offer /login instead). Explicit mcp/llm URLs are preserved. */
export function applyCloudFallback(config, url = CLOUD_URL) {
    const base = url.replace(/\/+$/, '');
    // Offline: never repoint at a cloud edge. Record the refusal so the caller can say
    // "offline, no local backend" instead of silently dialing out.
    if (config.offline) {
        config.cloudRefused = base;
        return;
    }
    // The import-time TLS gate may have relaxed verification for a private
    // fleet; the bearer/PAT is about to go to a PUBLIC edge, so restore strict TLS
    // BEFORE anything connects there.
    reconcileTlsForEndpoint(base);
    config.genesisUrl = base;
    // A loopback MCP url is the dead local gateway once we fail over;
    // only a non-loopback explicit mcp_url is preserved.
    const keepMcp = config.mcpUrl && !isLoopback(config.mcpUrl);
    config.mcpUrl = keepMcp ? config.mcpUrl : (base === CLOUD_URL ? CLOUD_MCP_URL : `${base}/mcp`);
    config.llmUrl = config.llmUrl || `${base}/v1`;
    config.inferenceMode = 'raw'; // cloud edge = raw /v1, no local Genesis pipeline
    config.backendType = 'adk'; // gateway/OpenAI-compatible code path
    config.backendName = 'AitherGateway';
    // Repoint /login at the PUBLIC identity edge — but only if it's still the local
    // default. Otherwise the "run /login" we offer would hit a dead 127.0.0.1:8115.
    if (isLoopback(config.identityUrl))
        config.identityUrl = CLOUD_IDENTITY_URL;
    config.autoFailover = true;
}
export function loadConfig() {
    const home = homedir();
    const configDir = join(home, '.aither');
    // Layered: /usr/lib/awsh/shell.yaml < shell.d/*.yaml < /etc/awsh/shell.yaml
    // < ~/.aither/shell.yaml (offline.ts). The system layers exist only on a machine image
    // (awnix); elsewhere this is the user file alone, as before. Parsing splits on /\r?\n/
    // -- a CRLF file split on '\n' once silently dropped every line on Windows.
    // AWSH_CONFIG_ROOT relocates the system layers (tests, chroots).
    const fileConfig = loadLayeredConfig({
        home,
        root: (process.env.AWSH_CONFIG_ROOT || '').trim() || undefined,
    }).values;
    // Load auth from shared ~/.aither/auth.json.
    // Normally auto-provision root (like Linux console login). But when
    // AITHER_REQUIRE_AUTH is set (remote endpoints), do NOT — leave the session
    // unauthenticated so the shell forces a real device-flow login.
    const requireAuth = !isRootProvisioningAllowed();
    let authToken = getActiveToken();
    if (!authToken && !requireAuth) {
        ensureRootProfile();
        authToken = getActiveToken();
    }
    const authUser = getActiveUser();
    // --gateway / AITHER_GATEWAY_URL: one knob to become a portable thin client
    // pointed at the public gateway for BOTH tools and inference. It defaults the
    // API/MCP/LLM URLs to the gateway and forces raw inference unless overridden.
    const gatewayUrl = (process.env.AITHER_GATEWAY_URL || fileConfig.gateway_url || '').replace(/\/+$/, '');
    // AITHER_API_URL is the canonical env var; AITHER_GENESIS_URL is legacy alias.
    // An endpoint from ANY explicit source (env, config file, or --gateway via
    // gatewayUrl) is "pinned" — honored as-is. Only the bare 127.0.0.1 DEFAULT
    // (nothing set) is eligible for automatic cloud failover.
    const explicitEndpoint = process.env.AITHER_API_URL
        || process.env.AITHER_GENESIS_URL
        || fileConfig.api_url
        || fileConfig.genesis_url
        || gatewayUrl;
    const apiUrl = explicitEndpoint || 'http://127.0.0.1:8001';
    const rawMode = (process.env.AITHER_INFERENCE_MODE || fileConfig.inference_mode || '').toLowerCase();
    const inferenceMode = rawMode === 'genesis' || rawMode === 'raw' || rawMode === 'auto'
        ? rawMode
        : (gatewayUrl ? 'raw' : 'auto');
    const mcpUrl = process.env.AITHER_MCP_URL
        || fileConfig.mcp_url
        || (gatewayUrl ? `${gatewayUrl}/mcp` : '');
    const llmUrl = process.env.AITHER_LLM_URL
        || fileConfig.llm_url
        || (gatewayUrl ? `${gatewayUrl}/v1` : '');
    // Build per-role provider map: each role can have its own model/endpoint/key
    const providers = {};
    for (const role of ['orchestrator', 'reasoning', 'perception']) {
        const prov = roleProvider(role, fileConfig);
        if (prov)
            providers[role] = prov;
    }
    return {
        genesisUrl: apiUrl,
        defaultAgent: process.env.AITHER_AGENT || fileConfig.default_agent || 'aither',
        sessionId: randomUUID(),
        historyFile: join(configDir, 'shell_history'),
        model: process.env.AITHER_MODEL || fileConfig.model || undefined,
        identityUrl: process.env.AITHER_IDENTITY_URL || fileConfig.identity_url || 'http://127.0.0.1:8115',
        mcpUrl,
        inferenceMode,
        llmUrl,
        requireAuth,
        authToken,
        authUser,
        backendType: 'unknown',
        backendName: '',
        endpointPinned: !!explicitEndpoint,
        providers: Object.keys(providers).length > 0 ? providers : undefined,
        offline: isOffline(process.env, fileConfig),
    };
}
// ── Active config bridge ──────────────────────────────────────────────────
// A process-wide reference to the loaded config so deep helpers (e.g. MCP tool
// invocation in commands.ts) can resolve mcpUrl/authToken without threading
// `config` through every call site. Set once at REPL/headless startup.
let _activeConfig = null;
export function setActiveConfig(config) {
    _activeConfig = config;
}
export function getActiveConfig() {
    return _activeConfig;
}
let _localDaemonBooting;
export function noteLocalDaemonBooting(note) {
    _localDaemonBooting = note;
}
export function localDaemonBootingNote() {
    return _localDaemonBooting;
}
/** The message for a cloud 401. Pure so the test can pin both branches. */
export function cloudSignInHint(booting, now = Date.now()) {
    if (booting) {
        const age = Math.max(0, Math.round((now - booting.since) / 1000));
        return (`The local agent daemon at ${booting.url} was still booting (launched ${age}s ago) ` +
            `so this turn reached the cloud gateway, which needs a sign-in. ` +
            `Retry in a moment for the free local backend, or run \x1b[36m/login\x1b[0m to use the cloud.`);
    }
    return (`Cloud gateway requires sign-in — run \x1b[36m/login\x1b[0m to authenticate, ` +
        `or start local AitherOS to use the free local backend.`);
}
