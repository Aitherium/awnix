/**
 * No credential leaves this process for a port on this machine another account holds.
 *
 * A local port is first-come. On a shared machine (awnix gives every uid its own
 * daemon ports from a formula anyone can read) another local user can bind ours while
 * our daemon is down, and whatever we then send -- the account bearer (Authorization,
 * X-API-Key), the harness bearer, the awdk daemon token -- is theirs to replay.
 * localDaemonToken() already withholds the daemon token; this guard covers EVERY
 * credential on EVERY fetch (headers, login/2FA body fields, `?token=` queries), so a
 * new call site cannot reopen the hole. Websockets do not go through fetch: relay.ts
 * and terminal.ts call refuseForeignListener() before they connect.
 *
 * Linux: every LISTEN row (/proc/net/tcp{,6}) reachable through the URL must belong to
 * our uid or to root (root can read our credential files anyway, and owns the fleet's
 * published ports). A table we cannot read refuses (fail closed). No LISTEN row at all
 * passes: the bytes then go nowhere (refused) or through a root-installed DNAT rule,
 * which is how rootful podman publishes a port. localDaemonToken() stays stricter and
 * withholds the daemon token there too. Elsewhere the kernel cannot say, and the guard
 * is a no-op. "This machine" is loopback plus, on Linux, any address on a local
 * interface and any name resolving to one: a URL naming our LAN IP or hostname reaches
 * a 0.0.0.0 squatter just as well. Remote hosts are not its concern.
 */
/** True when a request body (JSON text, URLSearchParams or a plain object) names a credential field. */
export declare function bodyCarriesCredential(body: unknown): boolean;
/** True when the URL's query string names a credential field (`?token=`). */
export declare function urlCarriesCredential(url: string): boolean;
export interface GuardEnv {
    procNet: string;
    uid: number | null;
    linux: boolean;
    /** Tests only: this machine's interface addresses, hostname and resolver. */
    interfaces?: () => string[];
    hostname?: () => string;
    lookup?: (host: string) => Promise<string[]>;
}
/**
 * An address in the form /proc/net decodes it to (client.ts decodeProcAddr): IPv4
 * dotted, an IPv4-mapped IPv6 address as its IPv4, `::` / `::1`, and any other IPv6 as
 * eight uncompressed lower-case hex groups. A zone id (`%eth0`) is dropped. Not an IP: ''.
 */
export declare function canonicalAddr(ip: string): string;
/**
 * The addresses on THIS machine a client dialling `host` may reach, else [] (remote).
 * Loopback names and literals first (connectTargets); then, on Linux, an IP literal
 * assigned to a local interface, or a name that resolves to one (os.hostname(), the
 * LAN name, ...). A name that cannot be resolved is remote -- except our own hostname,
 * which throws (the caller refuses: we cannot tell where it goes).
 */
export declare function localTargets(host: string, env: GuardEnv): Promise<string[]>;
/** True when any header named in CREDENTIAL_HEADERS carries a non-empty value. */
export declare function carriesCredential(headers: unknown): boolean;
/**
 * Why a credential must NOT go to `url`, or null when it may. Only URLs that reach THIS
 * machine are judged, on Linux: every listener reachable through the URL -- on the
 * target address itself or on the wildcard 0.0.0.0 / :: for that port -- must belong
 * to us or root.
 */
export declare function credentialTargetProblem(url: string, env?: GuardEnv): Promise<string | null>;
/** Rejects when `url` reaches a port on this machine we do not own. For a transport known
 *  to carry a credential (a websocket join, a tokened query): await it BEFORE connecting. */
export declare function refuseForeignListener(url: string, env?: GuardEnv): Promise<void>;
/** Rejects before a credential (header, body field or query field) is sent to a port on
 *  this machine we do not own. */
export declare function assertCredentialTarget(url: string, headers: unknown, env?: GuardEnv, body?: unknown): Promise<void>;
type FetchFn = typeof fetch;
/** `inner`, refusing (rejecting) any request whose credentials would reach a foreign listener. */
export declare function guardFetch(inner: FetchFn, env?: GuardEnv): FetchFn;
/** Wrap the process-wide fetch once. Called first thing by the CLI entry point. */
export declare function installCredentialGuard(): void;
export {};
