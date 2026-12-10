/**
 * Sessions cockpit view — read-only observation of unified session roster.
 *
 * Pure render function following the TUI view seam: (sessions, width) → string[].
 * Handles status color-coding via theme.ts COLORS, and respects wide-character
 * boundaries (emoji offset guard).
 *
 * Layout:
 *   - Header: "Sessions"
 *   - Column headers: name | cwd | branch | orig | cap | status | age | tok | summary
 *   - Session rows, scrollable
 *   - Footer: fleet summary (counts by status)
 */
import { type UnifiedSession } from '../sessions-client.js';
/** Semantic tone for a status word. */
export type StatusTone = 'accent' | 'warn' | 'muted' | 'error' | 'text';
/**
 * Map a status word to its tone. Covers the vocabulary the daemon actually
 * emits (session_directory.py: `blocked?` for an unanswered tool call, `exited`
 * for a stopped/failed session) as well as the legacy words, so an exited or
 * possibly-blocked row is never rendered in the neutral default colour -- those
 * are exactly the two rows an operator must not miss.
 */
export declare function sessionStatusTone(status: string): StatusTone;
export interface SessionsColumnLayout {
    widths: {
        name: number;
        cwd: number;
        summary: number;
        branch: number;
        tokens: boolean;
    };
}
/**
 * Width budget for the sessions table. Pure: (terminal width) -> column widths.
 * The optional tok and branch columns collapse (in that order of priority:
 * tok survives longer than branch) before the name column is squeezed.
 */
export declare function sessionsColumnLayout(width: number): SessionsColumnLayout;
/**
 * Pure render function: build the sessions cockpit panel.
 *
 * Returns an array of pre-rendered, width-bounded lines suitable for blessed.box.
 * Each line is pre-colored (chalk ANSI) and includes width guards for emoji.
 *
 * Layout:
 *   - Header: "Sessions (Ctrl+S)"
 *   - Empty-state message if no sessions
 *   - Column headers (name, cwd, origin, status, age, summary)
 *   - One row per session, colored by status
 *   - Footer: fleet summary counts
 *   - Padding to pane height to prevent emoji ghosting
 */
export declare function buildSessionsPanel(sessions: UnifiedSession[], width: number, opts?: {
    source?: 'daemon' | 'local';
    daemonError?: string;
}): string[];
