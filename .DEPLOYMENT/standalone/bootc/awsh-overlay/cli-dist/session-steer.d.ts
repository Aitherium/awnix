/**
 * Steer the session focused in the cockpit (slice 2 of the sessions cockpit).
 *
 * The focus viewer's input line lands here. It rides the SAME path as the CLI verb
 * `aither harness tell`: a human steering event published to the daemon's room
 * (POST /events, harness-client.tellEvent), then the daemon's `steering_receipt`
 * says what actually happened. One path means the cockpit and the CLI can never
 * disagree about where a line went.
 *
 * What the operator is told BEFORE anything is sent is decided from the row's
 * `actions` (GET /sessions/unified, adk/harnesses/session_verbs.py row_actions): the
 * daemon decides each verb ONCE, next to the rows, with a `why_not` reason for every
 * verb it refuses. The steering event is delivered by the daemon's dispatcher on the
 * pty tier (`input`) or the steering mailbox (`message`), so:
 *   - input true     the line lands now (a daemon-owned pty).
 *   - message true   queued; the session's prompt hook drains it at its next turn.
 *   - neither        refused locally with the daemon's own why_not -- nothing is
 *                    published, because a line queued for a process that will never
 *                    read it is a lie.
 * A row without `actions` (an older daemon, or rows read from disk because the daemon
 * is down) falls back to the legacy `steer_capability` tier.
 */
import type { UnifiedSession } from './sessions-client.js';
export type SteerApi = <T>(path: string, init?: RequestInit) => Promise<T>;
export interface SteerPlan {
    allowed: boolean;
    /** When the line should land, per the row's capability tier. */
    when: 'now' | 'turn-boundary' | null;
    /** One line for the operator, shown before (refusal) or with (accept) the send. */
    note: string;
}
/** The daemon's per-row verb decision (session_verbs.row_actions). */
export interface RowActions {
    message?: boolean;
    interrupt?: boolean;
    focus?: boolean;
    input?: boolean;
    why_not?: Record<string, string>;
}
export type SteerRow = Pick<UnifiedSession, 'steer_capability' | 'status'> & {
    actions?: RowActions | null;
};
/** Pure: what a steer on this row will do, decided from the daemon's row.actions. */
export declare function steerPlan(session: SteerRow): SteerPlan;
export interface SteerResult {
    ok: boolean;
    message: string;
}
export interface SteerOptions {
    api?: SteerApi;
    /** How long to wait for the daemon's receipt. */
    receiptTimeoutMs?: number;
    pollMs?: number;
}
/**
 * Send `text` to the focused session. Never throws: the caller is an input line in a
 * TUI overlay, and a stack trace there is worse than a one-line reason.
 */
export declare function steerFocusedSession(session: Pick<UnifiedSession, 'id' | 'title'> & SteerRow, text: string, opts?: SteerOptions): Promise<SteerResult>;
