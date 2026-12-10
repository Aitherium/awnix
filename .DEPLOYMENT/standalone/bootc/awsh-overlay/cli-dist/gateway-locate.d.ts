/**
 * Find the two local planes awsh is useless without: the harness daemon (agents,
 * sessions, decision cards) and the AitherOS MCP gateway (fleet tools, the Atlas board).
 *
 * WHY (measured 2026-11-09, awsh as root in the awnix fleet distro):
 *   - `mcpUrl` defaulted to '' unless a gateway was configured, so `/board` and every
 *     MCP tool fell through to `POST /tools/call` on whatever chat backend the ladder
 *     picked -- there, the awdk demo agent on :8099, which has no fleet tools at all.
 *     The real gateway is `127.0.0.1:8182` (never `localhost`: `::1:8182` refuses).
 *   - The harness daemon runs on the Windows host. Inside awnix it is reachable only
 *     through the fleet bridge relay `10.89.0.1:8362`, never `127.0.0.1:8362`, and its
 *     bearer lives in the WINDOWS user's `~/.aither/harness_token`, not root's.
 *
 * Every candidate is PROBED, never assumed, and a found endpoint is exported to this
 * process's env (`AITHER_HARNESS_URL` / `AITHER_HARNESS_TOKEN`) so the five sibling
 * daemon clients, which each read those two variables, all follow without a rewrite.
 * An explicit env value is always honoured verbatim and disables the search.
 */
export declare const LOCAL_HARNESS_URL = "http://127.0.0.1:8362";
export declare const LOCAL_MCP_GATEWAY = "http://127.0.0.1:8182";
/** The awnix podman bridge, where a socat relay forwards :8362 to the Windows host. */
export declare const FLEET_BRIDGE_IP = "10.89.0.1";
export interface LocateDeps {
    env?: NodeJS.ProcessEnv;
    home?: string;
    /** true inside any WSL distro. */
    isWsl?: boolean;
    readFile?: (path: string) => string | null;
    listDir?: (path: string) => string[];
    /** GET url with optional bearer; resolves to the HTTP status, 0 when unreachable. */
    probe?: (url: string, token?: string) => Promise<number>;
}
export declare function detectWsl(env?: NodeJS.ProcessEnv): boolean;
/** Pure: harness URLs to try, best first, de-duplicated. */
export declare function harnessUrlCandidates(env: NodeJS.ProcessEnv, isWsl: boolean, fileUrl?: string): string[];
/** Pure: MCP gateway base URLs (no `/mcp`) to try, best first. */
export declare function gatewayUrlCandidates(env: NodeJS.ProcessEnv, configuredMcpUrl?: string): string[];
/**
 * Pure: where a bearer FILE may live, best first. Inside WSL the owner's Windows
 * profile is mounted under /mnt/c (and /var/mnt/c on an image-based distro); a file
 * there is used only when exactly ONE Windows profile carries it -- two would be a
 * guess about whose credential to send.
 */
export declare function tokenFileCandidates(name: string, home: string, isWsl: boolean, listDir: (p: string) => string[]): string[];
export interface Located {
    url: string;
    token: string;
    tried: string[];
}
/**
 * Find a harness daemon that answers /health AND accepts a bearer on /agents.
 * On success exports AITHER_HARNESS_URL/AITHER_HARNESS_TOKEN into `env` (process.env
 * by default). Returns null with nothing exported when no candidate answers.
 */
export declare function locateHarness(deps?: LocateDeps, fileUrl?: string): Promise<Located | null>;
/**
 * Find the MCP gateway (`<base>/health` == 200) and the bearer the stdio bridge uses
 * (`~/.aither/session-bearer`). Returns `{url: <base>/mcp, token}` or null.
 */
export declare function locateMcpGateway(deps?: LocateDeps, configuredMcpUrl?: string, fallbackToken?: string): Promise<Located | null>;
