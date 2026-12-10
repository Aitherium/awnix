/**
 * AitherSecrets — the vault client awsh never had.
 *
 * awdk has `adk vault` (`adk/vault_lockbox.py`, an 850-line client with a
 * keyring, PIN unlock, agent credentials and a local encrypted fallback) and
 * awdk's Python shell has a `/secret` plugin. The awsh CLI had NEITHER: only
 * `credential-guard.ts` (refuse to send a credential to a strange listener) and
 * `secret-input.ts` (read a secret without echoing it). A person told to "put
 * it in the vault" from awsh had no verb for it, which is why the vault felt
 * like it did not exist outside the Python lane.
 *
 * This is the transport, kept deliberately small and pure so it can be tested
 * without a vault: URL and credential resolution, four calls, and parsers that
 * accept the two body shapes the service actually returns.
 *
 * THE CONTRACT (AitherGenesis/routers/secrets_proxy.py, the host-reachable
 * path that authenticates a session and routes to the vault service):
 *   GET    /secrets           -> {"secrets": [{"name": …} | "NAME"]} or [ … ]
 *   GET    /secrets/{name}    -> "value" or {"value": "…"}
 *   POST   /secrets           {name, value, secret_type, access_level, …}
 *   DELETE /secrets/{name}
 *   GET    /health            -> {"service": "…"}
 *
 * Never log a value, never put one in an error message: callers get a masked
 * form and an explicit `reveal` boolean instead.
 */
export type FetchLike = (url: string, init?: {
    method?: string;
    headers?: Record<string, string>;
    body?: string;
    signal?: AbortSignal;
}) => Promise<{
    ok: boolean;
    status: number;
    json(): Promise<unknown>;
}>;
export interface SecretEntry {
    name: string;
    type?: string;
    store?: string;
}
export interface VaultReach {
    ok: boolean;
    detail: string;
}
/** The parts of the environment this client reads. Kept explicit so the
 *  resolution order is testable instead of implied by `process.env`. */
export interface VaultEnv {
    AITHER_SECRETS_URL?: string;
    AITHERSECRETS_URL?: string;
    AITHER_ADMIN_KEY?: string;
    AITHER_INTERNAL_SECRET?: string;
    AITHER_MASTER_KEY?: string;
}
/**
 * Where the vault is.
 *
 * `AITHER_SECRETS_URL` / `AITHERSECRETS_URL` (both spellings are in the tree;
 * docker-compose.aitheros.yml sets the first, the awdk plugin honours both) win.
 * The default is the Genesis proxy on 127.0.0.1:8001, NOT the vault container
 * address: a session bearer is what the host has, and the proxy is the path that
 * accepts it. A container sets the env var and talks to 8111 directly.
 */
export declare function resolveSecretsUrl(env?: VaultEnv): string;
/**
 * Headers for a vault call: an operator key when this machine holds one, else
 * the logged-in session bearer the caller hands in. Neither present is an
 * honest failure at the call site, not an empty header set.
 */
export declare function vaultHeaders(env?: VaultEnv, bearer?: string | null): Record<string, string>;
/** True when nothing could authenticate the call. */
export declare function missingCredential(env?: VaultEnv, bearer?: string | null): boolean;
/** Names only. Accepts `{secrets: [...]}`, a bare array, string items, and
 *  `{name: …}` items — the proxy has answered in all four shapes. */
export declare function parseSecretsList(body: unknown): SecretEntry[];
/** A value, from either body shape. An absent or non-string value is null —
 *  never a stringified object that would be printed as if it were a secret. */
export declare function parseSecretValue(body: unknown): string | null;
/** What a person may see of a value without asking to reveal it. */
export declare function maskValue(value: string): string;
export interface VaultClient {
    list(): Promise<SecretEntry[]>;
    get(name: string): Promise<string | null>;
    set(name: string, value: string, type?: string): Promise<boolean>;
    remove(name: string): Promise<boolean>;
    health(): Promise<VaultReach>;
}
/**
 * Build a client. `fetchImpl` is injected (Node's global fetch by default) so a
 * test can drive every branch — including the 404 that means "no such secret",
 * which must be null and not an exception.
 */
export declare function createVaultClient(opts: {
    url?: string;
    headers: Record<string, string>;
    fetchImpl?: FetchLike;
    timeoutMs?: number;
}): VaultClient;
