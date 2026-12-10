/**
 * Resolve base URLs + auth headers for the auxiliary AitherOS services the TUI
 * talks to directly (AitherSense affect :8096, AitherVoice :8084).
 *
 * Principle (owner directive): do NOT assume localhost/no-auth. When the shell
 * is pointed at a remote endpoint (gateway.aitherium.com / mcp.aitherium.com),
 * these services must be reached THROUGH the gateway with the shell's API key
 * (aither_sk_live_* → Bearer + X-API-Key), exactly like the main GenesisClient.
 * Only a genuine localhost endpoint uses the direct perception ports over the
 * internal CA (where local calls are unauthenticated by design).
 */
export interface EndpointConfig {
    genesisUrl: string;
    mcpUrl?: string;
    authToken?: string | null;
    tenantId?: string | null;
    userId?: string | null;
}
export interface ResolvedEndpoint {
    /** Service root — callers append the action path (e.g. '/synthesize', '/affect'). */
    baseUrl: string;
    /** Auth + tenancy headers to send (empty for local). */
    headers: Record<string, string>;
    /** True when routed through the authenticated gateway (vs. direct local port). */
    remote: boolean;
    /** Fallback URL for local voice (adk bridge at :8085 if AitherVoice :8084 unavailable). */
    fallbackUrl?: string;
}
/** Build the same auth headers the GenesisClient sends (Bearer + X-API-Key + tenancy). */
export declare function authHeaders(cfg: EndpointConfig): Record<string, string>;
/**
 * Resolve the endpoint for an auxiliary service.
 * - local  → direct perception port over the internal CA (voice :8084/voice, affect :8096)
 *            for voice, fall back to adk bridge at :8085/voice if :8084 unavailable
 * - remote → the gateway origin + service prefix, carrying the API key
 */
export declare function resolveServiceEndpoint(cfg: EndpointConfig, service: 'voice' | 'affect'): ResolvedEndpoint;
