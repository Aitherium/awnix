/**
 * `aither sessions live` — the unified sessions cockpit as a top-level command.
 *
 * Before this, `aither sessions` went ONLY to the Python adk-shell (the Claude session
 * resume browser), and the cockpit over GET /sessions/unified was reachable solely by
 * Ctrl+S inside the TUI REPL. The Python verbs (browse, search, resume, restore, guard,
 * ingest and their flags) keep their route; `live`, `cockpit`, `--live` and `--watch`
 * render the cockpit here, from the daemon or -- when it is down -- from Claude's own
 * files, exactly like the overlay (same buildSessionsPanel, same fallback).
 */
import { type SessionsSnapshot } from './sessions-client.js';
/**
 * Pure: does `aither sessions <args>` mean the cockpit (true) or the Python shell?
 * Only the FIRST argument decides: `sessions ingest --watch` (the D-42 auto-sync verb)
 * and `sessions search live` belong to the Python verbs and must never be captured.
 */
export declare function wantsSessionsCockpit(args: string[]): boolean;
export interface SessionsCockpitDeps {
    snapshot?: () => Promise<SessionsSnapshot>;
    write?: (text: string) => void;
    width?: number;
    /** Test seam: stop a --watch loop after N frames. */
    maxFrames?: number;
    intervalMs?: number;
}
/** Render the cockpit once, or every 2 s with --watch/live until Ctrl+C. */
export declare function runSessionsCockpit(args: string[], deps?: SessionsCockpitDeps): Promise<number>;
