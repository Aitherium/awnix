/**
 * Typed HTTP client for the harness daemon's unified sessions endpoint.
 *
 * Reuses existing harness-client.ts conventions: bearer token resolution,
 * error handling, degradation path when daemon is unreachable. This module
 * is observation only; steering a focused row lives in session-steer.ts.
 */
/**
 * A unified session entry from GET /sessions/unified.
 * Fields exactly match the Python daemon's response contract.
 */
export interface UnifiedSession {
    id: string;
    title: string;
    cwd: string;
    harness: string;
    origin: 'daemon' | 'discovered';
    /** The daemon emits `exited` (session state exited/failed) and `blocked?` (a tool
     *  call with no result yet); `dead` / `waiting-permission` are legacy words kept so
     *  an older daemon's rows still type-check. */
    status: 'working' | 'waiting-input' | 'blocked?' | 'idle' | 'exited' | 'waiting-permission' | 'dead';
    last_activity_at: number;
    last_activity_summary: string;
    transcript_path: string;
    pid: number | null;
    steer_capability: 'full' | 'turn-boundary' | 'none';
    /** Git branch from the transcript's `gitBranch` (daemon >= cockpit grid). */
    branch?: string;
    /** Tokens spent: input + cache-creation + output, cache reads excluded. */
    tokens_spent?: number;
    harness_label?: string;
}
/**
 * Response shape from GET /sessions/unified.
 */
export interface UnifiedSessionsResponse {
    sessions: UnifiedSession[];
}
/**
 * Fetch unified sessions from the harness daemon.
 * Throws an error if the daemon is unreachable or the token is missing.
 * Caller is responsible for catching and emitting a clear error message.
 */
export declare function fetchUnifiedSessions(): Promise<UnifiedSession[]>;
/**
 * Format a single session row for the TUI display.
 * Pure function: (entry, column widths) → formatted string.
 *
 * Handles wide characters (emoji) correctly via wcwidth considerations.
 * Truncates long fields to fit within the pane width.
 *
 * Columns (left-to-right):
 *   - name: session name, truncated to nameWidth
 *   - cwd: working directory, truncated to cwdWidth (with ~ substitution)
 *   - origin: 'daemon' or 'discovered', short tag
 *   - status: status string, color-coded (applied by caller)
 *   - age: time since last_activity_at, human-readable (e.g. "2m")
 *   - summary: last_activity_summary, truncated to summaryWidth
 *
 * Returns a pre-colored string ready for blessed.list.
 */
export declare function formatSessionRow(entry: UnifiedSession, widths: {
    name: number;
    cwd: number;
    summary: number;
    branch?: number;
    tokens?: boolean;
}, opts?: {
    colorStatus?: (status: string) => string;
}): string;
/** Default width of the branch column. */
export declare const BRANCH_WIDTH = 14;
/**
 * Short tag for steer_capability, so every row says what can be done to it:
 * `full` (daemon-owned, steer any time), `turn` (a discovered tab, steerable at
 * a turn boundary), `none` (dead, or seen without the daemon -- look only).
 * Anything unrecognised renders as `?` rather than being guessed upward.
 */
export declare function capabilityTag(cap: string | undefined): string;
/** Compact token count: 950, 12.3k, 4.1M; '-' when unknown. */
export declare function formatTokens(n: number | undefined): string;
/**
 * Summarize the fleet: count sessions by status.
 * Pure function, no I/O.
 *
 * Returns a string like "12 sessions - 3 working, 2 waiting, 7 idle, 0 dead".
 */
export declare function summarizeFleet(sessions: UnifiedSession[]): string;
/** `C:\work\my-repo` -> `C--work-my-repo`, as Claude Code names project dirs. */
export declare function encodeProjectDir(cwd: string): string;
/** Read the last `maxBytes` of a file as text; '' when unreadable. */
export declare function readTail(path: string, maxBytes?: number): string;
export interface TranscriptStatus {
    status: UnifiedSession['status'] | 'blocked?' | 'unknown';
    last_activity_at: number;
    summary: string;
    branch: string;
}
/**
 * Derive status / last activity / summary / branch from a transcript tail.
 * A port of session_directory._derive_status_from_transcript, kept to the same
 * status vocabulary so a row reads the same with or without the daemon.
 */
export declare function deriveTranscriptStatus(tailText: string, nowSeconds?: number): TranscriptStatus;
export interface LocalDiscoveryOpts {
    /** Root holding `.claude/` (default: the user's home). */
    home?: string;
    /** Liveness probe; injectable so tests never depend on the machine's processes. */
    isAlive?: (pid: number) => boolean;
    now?: number;
}
/**
 * Enumerate live Claude Code sessions from Claude's own state files, without
 * the daemon. Excludes SDK/API entrypoints (as discovery.py does) and dead pids.
 */
export declare function discoverLocalSessions(opts?: LocalDiscoveryOpts): UnifiedSession[];
export interface SessionsSnapshot {
    sessions: UnifiedSession[];
    /** 'daemon' = the harness daemon answered; 'local' = read from disk because it did not. */
    source: 'daemon' | 'local';
    /** Why the daemon was not used (only when source === 'local'). */
    daemonError?: string;
}
/**
 * The cockpit's data source: the daemon when it answers, otherwise the direct
 * snapshot + JSONL read. Never throws -- a down daemon degrades the capability
 * column to `none`, it does not blank the screen.
 */
export declare function fetchSessionsWithFallback(fetcher?: () => Promise<UnifiedSession[]>, local?: () => UnifiedSession[]): Promise<SessionsSnapshot>;
export interface TranscriptTurn {
    role: 'user' | 'assistant' | 'tool';
    text: string;
}
/**
 * Turn transcript JSONL into the human-readable conversation: typed prompts,
 * assistant text, and one line per tool call. Machine turns Claude Code sends
 * down the user channel (tool results, system reminders) are dropped.
 */
export declare function transcriptTurns(tailText: string, maxTurns?: number): TranscriptTurn[];
/**
 * Resolve `/sessions focus <target>`: a 1-based row number, or an id / title
 * prefix. Returns undefined when nothing (or more than one row) matches.
 */
export declare function resolveSessionTarget(sessions: UnifiedSession[], target: string): UnifiedSession | undefined;
/** What `/sessions ...` means inside the REPL. */
export type SessionsRoute = {
    kind: 'cockpit';
} | {
    kind: 'focus';
    target: string;
} | {
    kind: 'traces';
    args: string;
};
/**
 * `/sessions` opens the cockpit (the same overlay as Ctrl+S);
 * `/sessions focus [n|id]` tails one session; `/sessions traces [id]` keeps
 * the old saved-trace listing reachable.
 */
export declare function routeSessionsCommand(args: string): SessionsRoute;
