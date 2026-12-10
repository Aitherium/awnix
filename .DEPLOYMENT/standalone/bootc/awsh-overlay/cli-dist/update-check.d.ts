/**
 * update-check.ts -- once a day, ask the npm registry whether a newer
 * @aitherium/awsh exists, and say so in one line.
 *
 * awsh had no update check at all: an install stayed on whatever version it
 * was set up with, and nothing ever said a release existed. The fix has three
 * constraints that shape everything below:
 *
 *  - Never slow a command down. The lookup runs in a DETACHED child process
 *    that writes the cache and exits; this process never waits for it, and
 *    the NEXT start prints the answer. Not an in-process request with an
 *    unref'd socket: measured 2026-10-07 on Windows/Node 25, a request to an
 *    unreachable host held process exit for 21s with `socket.unref()` applied
 *    (a pending libuv connect is a request, not a handle, and unref cannot
 *    touch it). The bun-compiled binary cannot `-e` a script, so it looks up
 *    in-process with a hard FETCH_TIMEOUT_MS cap instead.
 *  - Never nag. The notice prints at most once per CHECK_INTERVAL_MS, only to
 *    an interactive stderr, and only when the registry is strictly newer (a dev
 *    build ahead of npm is never told to "update" to an older release). A
 *    failed lookup is not retried until the interval passes either.
 *  - Say the command that works for THIS install. `npm i -g` is wrong for the
 *    bun-compiled binary, Homebrew and winget, so the install method is
 *    detected from where the running script lives.
 *
 * Off with AWSH_NO_UPDATE_CHECK=1 (or the family-wide AITHER_NO_UPDATE_CHECK=1),
 * and whenever the shell is offline (AITHER_OFFLINE=1 / `offline: true`).
 */
export declare const PACKAGE = "@aitherium/awsh";
export declare const REGISTRY_URL = "https://registry.npmjs.org/@aitherium%2Fawsh/latest";
export declare const CHECK_INTERVAL_MS: number;
export type InstallMethod = 'npm' | 'pnpm' | 'yarn' | 'bun' | 'brew' | 'winget' | 'binary' | 'source';
export interface UpdateCache {
    /** Newest version the registry reported; '' until a lookup has succeeded. */
    latest: string;
    /** Last successful lookup. */
    checkedAt: number;
    /** Last lookup STARTED, success or not -- what rate-limits lookups. */
    attemptedAt?: number;
    /** When the notice last printed; it prints at most once per CHECK_INTERVAL_MS. */
    notifiedAt?: number;
}
export declare function cachePath(home?: string): string;
export declare function updateCheckDisabled(env: NodeJS.ProcessEnv, offline: boolean): boolean;
/** True only when `latest` is strictly newer than `current`. */
export declare function isNewer(latest: string, current: string): boolean;
/**
 * How this copy of awsh was installed, from where its entry script and runtime
 * live. `compiled` = running as a bun --compile single-file executable.
 */
export declare function detectInstallMethod(o: {
    scriptPath: string;
    execPath: string;
    compiled: boolean;
}): InstallMethod;
/** The upgrade command for an install method, or null where none is ours to give. */
export declare function upgradeCommand(method: InstallMethod, latest: string): string | null;
export declare function readCache(path: string): UpdateCache | null;
export declare function writeCache(path: string, c: UpdateCache): void;
/** Merge a successful lookup into the cache, keeping notifiedAt/attemptedAt. */
export declare function recordLatest(path: string, latest: string, now?: number): void;
/**
 * GET the registry's `latest` manifest in-process; resolves the version or
 * null, and gives up after `timeoutMs` (destroying the request is what lets
 * the process exit -- see the header).
 */
export declare function fetchLatest(url?: string, timeoutMs?: number): Promise<string | null>;
/**
 * The detached lookup: a tiny CommonJS script run by this same `node`, with
 * the registry URL and cache file as argv. It writes the cache on success and
 * exits; stdio is ignored and the child is unref'd, so the shell never waits.
 */
export declare const CHILD_SCRIPT: string;
export interface UpdateCheckOptions {
    current: string;
    method: InstallMethod;
    cacheFile?: string;
    now?: number;
    /** In-process lookup (tests; the compiled binary). Omitted = detached child. */
    fetcher?: () => Promise<string | null>;
}
/**
 * The startup hook. Returns the one-line notice to print now (from the cache),
 * or null, and starts a background lookup when the last one is a day old.
 * Never throws and never waits on the network. `refresh` is an in-process
 * lookup it started, for callers (tests) that want to await it.
 */
export declare function checkForUpdate(o: UpdateCheckOptions): {
    notice: string | null;
    refresh?: Promise<void>;
};
/** Whether this process is a bun --compile executable (no `-e`, no node). */
export declare function isCompiledBinary(): boolean;
/** The install method of the running process. */
export declare function currentInstallMethod(): InstallMethod;
