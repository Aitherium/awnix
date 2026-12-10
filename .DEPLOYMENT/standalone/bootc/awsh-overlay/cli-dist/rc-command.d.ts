/**
 * `awsh rc` — remote control: make THIS machine reachable from your phone.
 *
 * It is an ALIAS, not a second implementation. `adk rc` (awdk) already signs the
 * machine in, enrols it, holds the outbound reverse link to the tunnel and
 * advertises the local session daemon with a per-node scoped token. Re-writing
 * any of that here would be a second thing to keep correct, and the credential
 * handling is the half that must never drift.
 *
 * Why the alias exists at all: the "+ Add device" screen on aitherium.com shows
 * ONE paste-able command, and on a machine that has awsh the command a person
 * already has in their hands is `awsh`. Telling them to install a Python package
 * first is a second door for a thing this shell can already reach (OFD).
 *
 * When `adk` is NOT on PATH this prints exactly `pip install awdk && adk rc` and
 * exits 2 — a NAMED refusal rather than a spawn error. `ENOENT` from a child
 * process reads as "awsh is broken"; the line above reads as "install this".
 * Exit 2 is "could not run", which is this repo's convention everywhere else and
 * is distinguishable from `adk rc` itself failing (its own non-zero code).
 *
 * Flags are forwarded VERBATIM — `--node-class`, `--harness-url`,
 * `--token-ttl-days`, `--api-key`, `--once`, `--help`. awdk's argparse is the
 * only validator; a copy of its flag table here would be wrong the first time
 * awdk added one.
 */
import { type SpawnSyncReturns } from 'node:child_process';
/** What we exit with when `adk` cannot be found. Not 1: this is "could not run". */
export declare const RC_MISSING_EXIT = 2;
/** The exact line a person may copy. Keep the literal — the sheet on the web shows it too. */
export declare const RC_INSTALL_LINE = "pip install awdk && adk rc";
/** Candidate executables, in order. Windows needs the `.exe` shim name first. */
export declare function adkCandidates(platform?: string): string[];
/** The message printed when nothing named `adk` answers. */
export declare function rcMissingMessage(): string;
type Spawn = (cmd: string, args: string[]) => SpawnSyncReturns<Buffer>;
export interface RcDeps {
    spawn?: Spawn;
    platform?: string;
    log?: (line: string) => void;
}
/**
 * Run `adk rc …`, or explain how to get it.
 *
 * Returns the child's exit code, or RC_MISSING_EXIT when no candidate ran. A
 * spawn that fails with an error (ENOENT and friends) is treated as "this
 * candidate is not here" and the next one is tried — never as a crash.
 */
export declare function runRcCommand(args: string[], deps?: RcDeps): number;
/** Where this account's sessions are reachable while the link is held (adk prints it too). */
export declare const RC_SESSIONS_URL = "https://api.aitherium.com/code";
/** The line `adk rc` prints once the link is up and it starts holding. */
export declare const RC_HOLDING_MARKER = "Holding the link";
/** How long `/rc` relays start-up output before handing the prompt back anyway. */
export declare const RC_STARTUP_WAIT_MS = 120000;
/** The slice of a ChildProcess this module uses (a fake in tests). */
export interface RcChild {
    pid?: number;
    stdout: NodeJS.ReadableStream | null;
    stderr: NodeJS.ReadableStream | null;
    on(event: string, cb: (...args: any[]) => void): unknown;
}
export type RcSpawnBackground = (cmd: string, args: string[]) => RcChild;
export interface RcSession {
    child: RcChild;
    startedAt: number;
    state: 'starting' | 'holding' | 'exited';
    exitCode: number | null;
    /** adk's own output up to the holding line: device, URLs and the QR. */
    header: string[];
    /** Everything after it (reach changes), newest last, capped. */
    tail: string[];
    nodeId: string;
}
/** The `/rc` session this shell holds, if any. */
export declare function currentRcSession(): RcSession | null;
/** Forget any session (tests only). */
export declare function resetRcSessionForTests(): void;
export interface RcSlashDeps {
    spawnBackground?: RcSpawnBackground;
    runForeground?: (args: string[]) => number;
    kill?: (session: RcSession) => void;
    platform?: string;
    log?: (line: string) => void;
    now?: () => number;
    startupWaitMs?: number;
}
/**
 * `/rc [status|stop] [adk rc flags…]` from inside the REPL.
 *
 * - `/rc` with a session already held prints its status; otherwise it starts
 *   `adk rc <flags>` in the background, relays its start-up output (device line,
 *   sessions URL, QR) and returns once adk reports it is holding the link.
 * - `/rc status` / `/rc stop` report on / stop the session this shell holds.
 * - `/rc --once` and `/rc --help` exit on their own, so they run in the foreground
 *   exactly as `awsh rc` does.
 *
 * Returns an exit-style code: 0 ok, non-zero adk's own (its output says why),
 * RC_MISSING_EXIT when there is no adk.
 */
export declare function runRcSlash(argv: string[], deps?: RcSlashDeps): Promise<number>;
export {};
