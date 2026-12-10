/**
 * AitherShell Installer Wizard
 * ===========================
 *
 * Non-technical user flow: one-click installer via interactive prompts.
 * Guides the user through device-flow login, license provisioning,
 * endpoint registration, and adk quickstart bootstrap.
 *
 * Endpoints called:
 *   POST /v1/licenses/issue       (Bearer token auth)
 *   POST /v1/endpoints/register   (X-License-Key header)
 *   POST /v1/workspace/sync       (X-License-Key header)
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
interface SystemInfo {
    cpu_count: number;
    gpu_name?: string;
    gpu_vram?: number;
    models_present: string[];
}
interface LicenseIssueResponse {
    license_key: string;
    tier: string;
    entitlements: Record<string, unknown>;
    expires_at: number;
    sync_interval: number;
}
interface EndpointRegisterResponse {
    endpoint_id: string;
    tenant_id: string;
    workspace_id: string;
    sync_interval: number;
}
interface WorkspaceSyncResponse {
    agent_roster: Record<string, unknown>[];
    provider_key_refs: string[];
    settings: Record<string, unknown>;
    cache_ttl: number;
}
export declare class OnboardingClient {
    private portalUrl;
    private authToken;
    constructor(portalUrl?: string);
    setAuthToken(token: string): void;
    /**
     * POST /v1/licenses/issue — Mint a license.
     * Requires: Bearer token in Authorization header
     * Returns: license_key, tier, entitlements, expires_at
     */
    issueLicense(tierRequest: string, hardwareId?: string): Promise<LicenseIssueResponse>;
    /**
     * POST /v1/endpoints/register — Register a compute endpoint.
     * Requires: license_key in request body
     * Returns: endpoint_id, tenant_id, workspace_id, sync_interval
     */
    registerEndpoint(licenseKey: string, nodeId: string, hostname: string, systemInfo: SystemInfo): Promise<EndpointRegisterResponse>;
    /**
     * POST /v1/workspace/sync — Sync workspace configuration.
     * Requires: X-License-Key header
     * Returns: agent_roster, provider_key_refs, settings, cache_ttl
     */
    syncWorkspace(licenseKey: string, workspaceId: string): Promise<WorkspaceSyncResponse>;
}
/**
 * Collect basic system info for the portal.
 */
export declare function collectSystemInfo(): SystemInfo;
/**
 * Check if Docker is running (best-effort).
 * Returns true if 'docker ps' succeeds, false otherwise.
 */
export declare function isDockerRunning(): boolean;
/**
 * Check if 'adk' command is on PATH.
 */
export declare function isAdkAvailable(): boolean;
/**
 * Run the interactive installation wizard.
 *
 * Flow:
 *   1. Welcome banner
 *   2. Check Docker (optional)
 *   3. Device-flow portal login
 *   4. Request license tier
 *   5. Detect system info
 *   6. Register endpoint
 *   7. Sync workspace
 *   8. Run 'adk quickstart-local' (bootstrap llama.cpp + GGUF model)
 *   9. Persist workspace config
 *   10. Print success message
 */
export declare function runWizard(client: GenesisClient, config: ShellConfig): Promise<void>;
export {};
