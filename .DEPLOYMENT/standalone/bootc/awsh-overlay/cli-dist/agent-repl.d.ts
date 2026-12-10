/**
 * `awsh agent [name]` -- a persistent, tool-using agent session in the terminal.
 *
 * The default awsh prompt talks to a CHAT backend (Genesis or an adk daemon): no
 * read/edit/bash, no resume, no named agent. That is the gap the owner named on
 * 2026-11-09 ("not the Claude Code replacement I want"). This REPL instead drives a
 * Claude Code session OWNED BY THE HARNESS DAEMON (:8362) as `claude --agent <name>`:
 * the same tools, hooks, skills, MCP servers and CLAUDE.md the owner has in Claude
 * Code, streamed turn by turn.
 *
 * Because the daemon owns the process, a session outlives this terminal: the cockpit,
 * the desk and `aither harness tell` can steer it, and `awsh agent <name>` in the same
 * directory reattaches to it (or wakes it from its own log when it died, or resumes
 * the Claude conversation by id when the daemon no longer knows it).
 */
import { HookTally } from './hook-events.js';
export declare const DEFAULT_AGENT = "aither";
export declare const DEFAULT_HARNESS = "claude";
export declare const DEFAULT_PERMISSION_MODE = "acceptEdits";
export interface AgentArgs {
    agent: string;
    harness: string;
    fresh: boolean;
    resume: string;
    permissionMode: string;
    cwd: string;
    model: string;
    /** One-shot: send this, print the answer, exit. */
    prompt: string;
}
/** Pure: `[name] [--harness claude|antigravity|codex|gemini|adk] [--new] [--resume id] [--permission-mode m] [--cwd d] [--model m] [-p text]`. */
export declare function parseAgentArgs(argv: string[], cwd?: string): AgentArgs;
/**
 * Pure: the cwd the harness daemon can open. Inside WSL the daemon is the WINDOWS
 * host's (reached over the fleet bridge), so `/mnt/c/x` and `/var/mnt/c/x` become
 * `C:\x`; a Linux-only path such as `/root` has no Windows twin and becomes ''
 * (the daemon's own default). Measured 2026-11-09: `awsh agent` from /root in awnix
 * failed "cwd does not exist: \var\roothome".
 */
export declare function hostCwd(cwd: string, crossesToWindows: boolean): string;
/** Pure: the POST /sessions body for a named-agent harness session. */
export declare function agentSessionBody(a: AgentArgs, claudeSessionId?: string): Record<string, unknown>;
export interface SessionRecord {
    id: string;
    agent: string;
    cwd: string;
    harness_session_id?: string;
    updated_at: number;
}
export declare const STORE_PATH: string;
export declare function storeKey(agent: string, cwd: string): string;
export declare function loadStore(path?: string): Record<string, SessionRecord>;
export declare function saveRecord(rec: SessionRecord, path?: string): void;
/** Pure: the terminal text for one harness event ('' = print nothing). */
export declare function renderEvent(ev: any): string;
export declare function endsTurn(ev: any): boolean;
export type Api = <T>(path: string, init?: RequestInit) => Promise<T>;
export interface ReplDeps {
    api: Api;
    write: (s: string) => void;
    readLine: (prompt: string) => Promise<string | null>;
    sleep?: (ms: number) => Promise<void>;
    storePath?: string;
    /** Local `/status`, `/cards`, `/board` -- injected so this module stays daemon-only. */
    local?: Record<string, (args: string) => Promise<void>>;
    /** True when this shell is in WSL and the daemon is the Windows host's (hostCwd). */
    crossesToWindows?: boolean;
}
/** A connection failure (the daemon is not there) vs a refusal (it answered no). */
export declare function isUnreachable(message: string): boolean;
export interface OpenedSession {
    id: string;
    cursor: number;
    how: 'live' | 'woken' | 'claude-resume' | 'new';
    harnessSessionId: string;
}
/**
 * Reattach, wake, resume or create -- in that order -- and never silently: the
 * caller prints `how`. `target` is a daemon session id or a Claude session id.
 */
export declare function openAgentSession(a: AgentArgs, deps: Pick<ReplDeps, 'api' | 'storePath'>): Promise<OpenedSession>;
/** Submit one turn and stream it to `write` until it ends. Returns the new cursor. */
export declare function runTurn(id: string, text: string, cursor: number, deps: Pick<ReplDeps, 'api' | 'write' | 'sleep'> & {
    hooks?: HookTally;
}, isInterrupted?: () => boolean): Promise<{
    cursor: number;
    harnessSessionId: string;
    ended: 'turn' | 'exited' | 'interrupted';
}>;
export declare const AGENT_REPL_HELP: string;
/** The REPL. Returns a process exit code; never throws for daemon errors. */
export declare function runAgentRepl(argv: string[], deps: ReplDeps): Promise<number>;
