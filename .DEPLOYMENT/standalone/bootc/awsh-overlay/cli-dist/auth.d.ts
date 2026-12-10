/**
 * AitherShell CLI Authentication
 * ================================
 *
 * Manages ~/.aither/auth.json — shared with the Python CLI.
 * Multi-profile support (local, cloud, enterprise).
 */
export interface AuthUser {
    id: string;
    username: string;
    display_name: string;
    email: string;
    roles: string[];
    tenant_id: string;
    tenant_slug: string;
}
export interface AuthProfile {
    endpoint: string;
    genesis_url: string;
    token_type: string;
    access_token: string;
    expires_at: string;
    user: AuthUser;
}
export interface AuthStoreData {
    version: number;
    active_profile: string;
    profiles: Record<string, AuthProfile>;
}
export declare function loadAuth(): AuthStoreData | null;
export declare function saveAuth(store: AuthStoreData): void;
export declare function getActiveProfile(): AuthProfile | null;
export declare function getActiveToken(): string | null;
export declare function getActiveUser(): AuthUser | null;
export interface ActingIdentity {
    user: AuthUser | null;
    /** Where the answer came from, so a caller can be honest about it. */
    source: 'session-bearer' | 'auth.json' | 'unresolved';
    /** True when a platform credential exists, whatever we could resolve from it. */
    hasCredential: boolean;
    detail?: string;
}
/** The platform session credential this machine actually sends. */
export declare function sessionBearerToken(): string | null;
/** Candidate hosts that can resolve a bearer to a person, best first. Offline, only
 *  loopback hosts: the bearer never leaves the machine and nothing dials a public edge. */
export declare function identityBases(offline?: boolean): string[];
/**
 * Resolve the bearer to a person. Never throws; never falls back to a name that
 * came from a different credential without SAYING it did.
 */
export declare function resolveActingIdentity(timeoutMs?: number): Promise<ActingIdentity>;
export declare function setProfile(name: string, profile: AuthProfile): void;
export declare function clearProfile(name: string): void;
/**
 * Local-root auto-provisioning is allowed UNLESS AITHER_REQUIRE_AUTH is set.
 * Parity with the Python ADK (awdk/adk/shell/auth.py:_is_root_provisioning_allowed).
 * Remote endpoints (e.g. the dev-workspace) set AITHER_REQUIRE_AUTH=1 to force a
 * real device-flow login as the user instead of silently becoming root.
 */
export declare function isRootProvisioningAllowed(): boolean;
/**
 * Ensure a profile exists for local sessions.
 * If a valid token already exists, return its profile.
 * Otherwise auto-provision the built-in root profile (like Linux console
 * auto-login) — UNLESS AITHER_REQUIRE_AUTH is set, in which case return null
 * so the caller forces device-flow login.
 */
export declare function ensureRootProfile(): AuthProfile | null;
export declare function loginWithPassword(endpoint: string, username: string, password: string): Promise<any>;
export declare function verify2FA(endpoint: string, tempToken: string, code: string): Promise<any>;
export declare function register(endpoint: string, username: string, password: string, email: string, inviteCode?: string): Promise<any>;
export declare function validateToken(endpoint: string, token: string): Promise<any | null>;
export declare function logoutSession(endpoint: string, token: string): Promise<void>;
export declare function requestEmailOTP(endpoint: string, usernameOrEmail: string): Promise<{
    otp_token: string;
    message: string;
}>;
export declare function verifyEmailOTP(endpoint: string, otpToken: string, code: string): Promise<any>;
export interface DeviceCodeResponse {
    device_code: string;
    user_code: string;
    verification_uri: string;
    verification_uri_complete: string;
    expires_in: number;
    interval: number;
}
export declare function requestDeviceCode(endpoint: string, clientName?: string): Promise<DeviceCodeResponse>;
export declare function pollDeviceToken(endpoint: string, deviceCode: string): Promise<{
    status: string;
    access_token?: string;
    user?: any;
    expires_at?: string;
}>;
export declare function buildProfile(endpoint: string, genesisUrl: string, data: any): AuthProfile;
