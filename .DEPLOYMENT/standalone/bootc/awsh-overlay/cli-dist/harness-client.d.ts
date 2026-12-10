/**
 * `aither harness …` — drive the AitherShell harness daemon from the shell.
 *
 * The daemon (adk harness serve) owns every session: Claude Code, Gemini CLI,
 * a real pty, a Linux TTY in a dev-workspace container, sovereign agents and
 * multi-agent group chat. This is a THIN client of it, exactly like
 * `adk harness` — which is the point: a session started here is the same
 * session the browser attaches to on aitherium.com, because neither of them
 * owns it.
 *
 * Deliberately a standalone module with no GenesisClient dependency: the
 * harness daemon is reachable when Genesis is not (it is the local process
 * supervisor), and coupling the two would make the shell useless offline.
 */
export declare function daemonUrl(): string;
/**
 * Bearer resolution mirrors the daemon's own order: env, then the file it
 * writes at first start. Returning '' rather than throwing lets the caller
 * emit one clear "start the daemon" message instead of a stack trace.
 */
export declare function daemonToken(): string;
export declare function api<T>(path: string, init?: RequestInit): Promise<T>;
export interface TellRow {
    id: string;
    title?: string;
    origin?: string;
    status?: string;
    harness_session_id?: string;
    extras?: Record<string, any>;
}
/**
 * Exactly-one resolution for `tell`. A target matches a row by id, by the Claude session id
 * the program carries (extras.harness_session_id), by a PREFIX of either, or by a
 * case-insensitive word in the title. Zero or many is a refusal, never a guess: measured
 * 2026-09-19 three tabs on stage were all titled "AitherOS-Fresh", which is exactly the
 * ambiguity that would put the owner's words in front of the wrong session.
 */
export declare function resolveTellTarget(rows: TellRow[], needle: string): TellRow[];
/** The steering event a human sends from awsh -- the desk's steerEvent envelope, same keys. */
export declare function tellEvent(targetId: string, text: string, room?: string): Record<string, unknown>;
/** Pure: the POST /sessions body for `aither harness wrap <harness> …`. */
export declare function wrapSessionBody(args: string[], cwd: string): Record<string, unknown>;
export interface WrapDeps {
    api?: <T>(path: string, init?: RequestInit) => Promise<T>;
    attach?: (id: string) => Promise<number>;
    log?: (line: string) => void;
}
/**
 * `aither harness wrap <harness>`: spawn a daemon-owned session and attach this
 * terminal to its pty. The daemon owns the process, so the tab is steerable from the
 * cockpit / desk / `tell` and survives the terminal closing.
 */
export declare function runWrap(args: string[], deps?: WrapDeps): Promise<number>;
/** Returns a process exit code. Never throws — the caller is a CLI entrypoint. */
export declare function runHarnessCommand(args: string[]): Promise<number>;
