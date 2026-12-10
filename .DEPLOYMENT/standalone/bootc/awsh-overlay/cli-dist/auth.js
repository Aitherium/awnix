/**
 * AitherShell CLI Authentication
 * ================================
 *
 * Manages ~/.aither/auth.json — shared with the Python CLI.
 * Multi-profile support (local, cloud, enterprise).
 */
import { readFileSync, writeFileSync, mkdirSync, chmodSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { homedir } from 'node:os';
import { isLoopbackUrl, shellIsOffline } from './offline.js';
// Resolved per call, never at import: loadConfig() already resolves homedir()
// on every call, and a HOME override (tests, embedders) after import must not
// leave this module writing into the old home while saveAuth() mkdirs the new
// one — that split ENOENTs on any machine whose ~/.aither doesn't exist yet.
const authFile = () => join(homedir(), '.aither', 'auth.json');
const AUTH_VERSION = 1;
/* ── Store operations ────────────────────────────────────────── */
export function loadAuth() {
    const file = authFile();
    if (!existsSync(file))
        return null;
    try {
        const data = JSON.parse(readFileSync(file, 'utf-8'));
        if (!data || data.version !== AUTH_VERSION)
            return null;
        return data;
    }
    catch {
        return null;
    }
}
export function saveAuth(store) {
    const dir = join(homedir(), '.aither');
    if (!existsSync(dir))
        mkdirSync(dir, { recursive: true });
    store.version = AUTH_VERSION;
    const file = authFile();
    writeFileSync(file, JSON.stringify(store, null, 2), 'utf-8');
    try {
        chmodSync(file, 0o600);
    }
    catch { /* Windows */ }
}
export function getActiveProfile() {
    const store = loadAuth();
    if (!store)
        return null;
    const name = store.active_profile || 'local';
    return store.profiles?.[name] ?? null;
}
export function getActiveToken() {
    const profile = getActiveProfile();
    if (!profile?.access_token)
        return null;
    if (profile.expires_at) {
        try {
            const exp = new Date(profile.expires_at);
            if (exp < new Date())
                return null;
        }
        catch { /* ignore parse errors */ }
    }
    return profile.access_token;
}
export function getActiveUser() {
    const profile = getActiveProfile();
    return profile?.user ?? null;
}
/** The platform session credential this machine actually sends. */
export function sessionBearerToken() {
    try {
        const value = readFileSync(join(homedir(), '.aither', 'session-bearer'), 'utf-8').trim();
        return value || null;
    }
    catch {
        return null;
    }
}
const IDENTITY_PATH = '/api/me/profile';
/** Candidate hosts that can resolve a bearer to a person, best first. Offline, only
 *  loopback hosts: the bearer never leaves the machine and nothing dials a public edge. */
export function identityBases(offline = shellIsOffline()) {
    const out = [];
    const profile = getActiveProfile();
    // "local" is a sentinel, not a URL -- resolving it produces `local/api/...`,
    // which is the same class of bug as adk's handoff (awdk/adk/server.py:1150).
    const endpoint = (profile?.endpoint || '').trim();
    if (/^https?:\/\//i.test(endpoint))
        out.push(endpoint.replace(/\/$/, ''));
    const env = (process.env.AITHER_PORTAL_URL || process.env.AITHER_ELYSIUM_URL || '').trim();
    if (env)
        out.push(env.replace(/\/$/, ''));
    out.push('http://127.0.0.1:3000');
    out.push('https://api.aitherium.com');
    const uniq = [...new Set(out)];
    return offline ? uniq.filter(isLoopbackUrl) : uniq;
}
/**
 * Resolve the bearer to a person. Never throws; never falls back to a name that
 * came from a different credential without SAYING it did.
 */
export async function resolveActingIdentity(timeoutMs = 4000) {
    const token = sessionBearerToken();
    const cached = getActiveUser();
    if (!token) {
        return cached
            ? { user: cached, source: 'auth.json', hasCredential: !!getActiveToken() }
            : { user: null, source: 'unresolved', hasCredential: false };
    }
    for (const base of identityBases()) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            const res = await fetch(`${base}${IDENTITY_PATH}`, {
                headers: { authorization: `Bearer ${token}` },
                signal: controller.signal,
            });
            if (!res.ok)
                continue;
            const body = (await res.json());
            if (!body || !body.username)
                continue;
            return {
                user: {
                    id: body.id || body.username,
                    username: body.username,
                    display_name: body.display_name || body.username,
                    email: body.email || '',
                    roles: Array.isArray(body.roles) ? body.roles : [],
                    tenant_id: body.tenant_id || '',
                    tenant_slug: body.tenant_slug || '',
                },
                source: 'session-bearer',
                hasCredential: true,
            };
        }
        catch {
            // try the next base
        }
        finally {
            clearTimeout(timer);
        }
    }
    return {
        user: null,
        source: 'unresolved',
        hasCredential: true,
        detail: 'a platform credential is present but no host could resolve it right now',
    };
}
export function setProfile(name, profile) {
    const store = loadAuth() ?? {
        version: AUTH_VERSION,
        active_profile: name,
        profiles: {},
    };
    store.profiles[name] = profile;
    store.active_profile = name;
    saveAuth(store);
}
export function clearProfile(name) {
    const store = loadAuth();
    if (!store)
        return;
    delete store.profiles[name];
    if (store.active_profile === name) {
        const remaining = Object.keys(store.profiles);
        store.active_profile = remaining[0] ?? '';
    }
    saveAuth(store);
}
/* ── Built-in root account (like Linux UID 0) ────────────────── */
const ROOT_PROFILE = {
    endpoint: 'local',
    genesis_url: 'https://localhost:8001',
    token_type: 'local',
    access_token: 'aither_root_local',
    expires_at: '',
    user: {
        id: 'root',
        username: 'root',
        display_name: 'root',
        email: '',
        roles: ['admin'],
        tenant_id: '',
        tenant_slug: '',
    },
};
/**
 * Local-root auto-provisioning is allowed UNLESS AITHER_REQUIRE_AUTH is set.
 * Parity with the Python ADK (awdk/adk/shell/auth.py:_is_root_provisioning_allowed).
 * Remote endpoints (e.g. the dev-workspace) set AITHER_REQUIRE_AUTH=1 to force a
 * real device-flow login as the user instead of silently becoming root.
 */
export function isRootProvisioningAllowed() {
    const v = (process.env.AITHER_REQUIRE_AUTH || '').toLowerCase();
    return !['1', 'true', 'yes', 'on'].includes(v);
}
/**
 * Ensure a profile exists for local sessions.
 * If a valid token already exists, return its profile.
 * Otherwise auto-provision the built-in root profile (like Linux console
 * auto-login) — UNLESS AITHER_REQUIRE_AUTH is set, in which case return null
 * so the caller forces device-flow login.
 */
export function ensureRootProfile() {
    const token = getActiveToken();
    if (token) {
        return getActiveProfile();
    }
    if (!isRootProvisioningAllowed()) {
        return null; // require-auth — no silent root; caller triggers `aither login`
    }
    // No valid session — provision root
    setProfile('local', ROOT_PROFILE);
    return ROOT_PROFILE;
}
/* ── Auth API calls ──────────────────────────────────────────── */
export async function loginWithPassword(endpoint, username, password) {
    const resp = await fetch(`${endpoint}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
        signal: AbortSignal.timeout(15000),
    });
    if (resp.status === 401) {
        const data = await resp.json().catch(() => ({}));
        if (data.requires_2fa)
            return { requires_2fa: true, temp_token: data.temp_token || '' };
        throw new Error('Invalid credentials');
    }
    if (!resp.ok) {
        const text = await resp.text().catch(() => '');
        throw new Error(`Login failed: HTTP ${resp.status} ${text}`);
    }
    return resp.json();
}
export async function verify2FA(endpoint, tempToken, code) {
    const resp = await fetch(`${endpoint}/auth/2fa/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ temp_token: tempToken, code }),
        signal: AbortSignal.timeout(15000),
    });
    if (resp.status === 401)
        throw new Error('Invalid 2FA code');
    if (!resp.ok)
        throw new Error(`2FA verification failed: HTTP ${resp.status}`);
    return resp.json();
}
export async function register(endpoint, username, password, email, inviteCode = '') {
    // Check capacity first
    try {
        const cap = await fetch(`${endpoint}/auth/alpha-capacity`, {
            signal: AbortSignal.timeout(5000),
        });
        if (cap.ok) {
            const data = await cap.json();
            if (!data.available)
                throw new Error('Registration is currently closed (alpha capacity reached)');
        }
    }
    catch (err) {
        if (err.message?.includes('closed'))
            throw err;
        // Endpoint may not exist; proceed
    }
    const body = { username, password, email };
    if (inviteCode)
        body.invite_code = inviteCode;
    const resp = await fetch(`${endpoint}/auth/register`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(15000),
    });
    if (resp.status === 409)
        throw new Error('Username or email already taken');
    if (!resp.ok) {
        const text = await resp.text().catch(() => '');
        throw new Error(`Registration failed: HTTP ${resp.status} ${text}`);
    }
    return resp.json();
}
export async function validateToken(endpoint, token) {
    try {
        const resp = await fetch(`${endpoint}/auth/me`, {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(10000),
        });
        if (resp.ok)
            return resp.json();
        return null;
    }
    catch {
        return null;
    }
}
export async function logoutSession(endpoint, token) {
    try {
        await fetch(`${endpoint}/auth/logout`, {
            method: 'POST',
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(5000),
        });
    }
    catch { /* best effort */ }
}
/* ── Email OTP ───────────────────────────────────────────────── */
export async function requestEmailOTP(endpoint, usernameOrEmail) {
    const body = {};
    if (usernameOrEmail.includes('@'))
        body.email = usernameOrEmail;
    else
        body.username = usernameOrEmail;
    const resp = await fetch(`${endpoint}/auth/email-otp/request`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(15000),
    });
    if (!resp.ok)
        throw new Error(`OTP request failed: HTTP ${resp.status}`);
    return resp.json();
}
export async function verifyEmailOTP(endpoint, otpToken, code) {
    const resp = await fetch(`${endpoint}/auth/email-otp/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ otp_token: otpToken, code }),
        signal: AbortSignal.timeout(15000),
    });
    if (resp.status === 401)
        throw new Error('Invalid code');
    if (resp.status === 429)
        throw new Error('Too many attempts');
    if (!resp.ok)
        throw new Error(`OTP verify failed: HTTP ${resp.status}`);
    return resp.json();
}
export async function requestDeviceCode(endpoint, clientName = 'AitherShell') {
    const resp = await fetch(`${endpoint}/auth/device/code`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_name: clientName }),
        signal: AbortSignal.timeout(15000),
    });
    if (!resp.ok)
        throw new Error(`Device code request failed: HTTP ${resp.status}`);
    return resp.json();
}
export async function pollDeviceToken(endpoint, deviceCode) {
    const resp = await fetch(`${endpoint}/auth/device/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_code: deviceCode }),
        signal: AbortSignal.timeout(15000),
    });
    if (resp.status === 400) {
        const data = await resp.json().catch(() => ({}));
        if (data.detail === 'expired_token')
            throw new Error('Device code expired');
        if (data.detail === 'invalid_device_code')
            throw new Error('Invalid device code');
        throw new Error(data.detail || 'Device code error');
    }
    if (!resp.ok)
        throw new Error(`Poll failed: HTTP ${resp.status}`);
    return resp.json();
}
/* ── Profile builder ─────────────────────────────────────────── */
export function buildProfile(endpoint, genesisUrl, data) {
    const token = data.access_token || data.token || '';
    const user = data.user || {};
    return {
        endpoint,
        genesis_url: genesisUrl,
        token_type: data.token_type || 'session',
        access_token: token,
        expires_at: data.expires_at || '',
        user: {
            id: user.id || '',
            username: user.username || '',
            display_name: user.display_name || user.username || '',
            email: user.email || '',
            roles: user.roles || [],
            tenant_id: user.tenant_id || '',
            tenant_slug: user.tenant_slug || '',
        },
    };
}
