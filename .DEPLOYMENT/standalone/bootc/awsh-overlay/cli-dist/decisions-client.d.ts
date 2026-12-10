/**
 * `aither decisions …` — first-class decision-card surface for the CLI.
 *
 * The daemon (adk harness serve) owns the decision store at ~/.aither/decisions.
 * This is a THIN client of it, modeled after `aither harness` and `aither room`.
 * The daemon is reachable when Genesis is not (it is the local process supervisor),
 * so this must not depend on backend resolution.
 */
interface Card {
    id: string;
    title: string;
    summary: string;
    detail: string;
    kind: 'decision' | 'blocked' | 'info' | 'critical';
    urgency: 'normal' | 'high' | 'critical';
    options: Array<{
        key: string;
        label: string;
        consequence: string;
        recommended?: boolean;
    }>;
    default_key?: string;
    facts: string[];
    notes: Array<{
        text: string;
    }>;
    created_at: number;
    deadline?: number | null;
    status: 'open' | 'answered' | 'cancelled' | 'expired';
    answer?: string;
    answer_note?: string;
    answered_at?: number;
    answered_via?: string;
    source?: {
        session_id?: string;
        agent?: string;
        cwd?: string;
        branch?: string;
        host?: string;
        pid?: number;
        session_pid?: number;
        transcript?: string;
    };
}
/** Every open card, mapped for the beam. */
export declare function fetchBeamCards(): Promise<import('./beam.js').BeamCard[]>;
/** The card in full, for the viewer opened from the bar. */
export declare function fetchDecision(id: string): Promise<Card>;
/** Answer a card from inside the TUI. Never publishes anything by itself. */
export declare function answerDecision(id: string, choice: string, note?: string): Promise<void>;
/**
 * Claude Code sessions that are alive AND not busy — the same rule the status
 * line uses for `cc-waiting:` cards. A finished session's resolve hook never
 * fires again, so its card would otherwise count forever (8 did, up to 13 days).
 * Returns null when the directory cannot be read: unknown must not hide an ask.
 */
export declare function liveWaitingSessionIds(): Promise<Set<string> | null>;
/** Returns a process exit code. Never throws — the caller is a CLI entrypoint. */
export declare function runDecisionsCommand(args: string[]): Promise<number>;
export {};
