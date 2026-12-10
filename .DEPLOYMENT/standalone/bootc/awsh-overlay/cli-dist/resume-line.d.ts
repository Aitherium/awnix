/** Records older than this are not "where you left off" any more. */
export declare const RESUME_MAX_AGE_SEC: number;
/** Other threads count toward "+N more" only while touched this recently. */
export declare const LIVE_THREAD_SEC = 86400;
export interface FocusRecord {
    sessionId: string;
    goal: string;
    next: string;
    latestAsk: string;
    updated: number;
}
export interface ResumeOptions {
    /** `~/.aither/focus` unless `AITHER_FOCUS_DIR` (the hook's own override). */
    focusDir?: string;
    /** `~/.aither/session-labels` unless `AWRELAY_SESSION_LABELS`. */
    labelsDir?: string;
    nowSec?: number;
}
/** Collapse whitespace and clip at a word boundary (law: truncation is never silent). */
export declare function clip(text: string, max: number): string;
/** A readable title: paste/image markers gone, URLs reduced to their last path
 *  segment (`https://github.com/wizzense/i-have-adhd` → `i-have-adhd`), whitespace
 *  collapsed, clipped at 60 on a word boundary. */
export declare function cleanTitle(text: string, max?: number): string;
/** "2 h ago" / "15 min ago" / "3 d ago" — specific, never vague. */
export declare function ageWords(sec: number): string;
/** The transcript's `entrypoint` ("cli" when the owner typed `claude`), or '' when
 *  the head cannot be read — unknown is not evidence, so it is not excluded. */
export declare function transcriptEntrypoint(path: string): string;
/** True when the record carries a marker of a program-launched session. */
export declare function isMachineSession(r: Record<string, unknown>): boolean;
/** Fresh OWNER focus records, newest first, one per session. Never throws. */
export declare function loadFocusRecords(opts?: ResumeOptions): FocusRecord[];
/** The home lines: the newest owner thread, then the count of the other LIVE ones. */
export declare function formatResume(recs: FocusRecord[], nowSec?: number): string[];
/** Everything the call site needs: `[]` whenever there is nothing worth saying. */
export declare function resumeLines(opts?: ResumeOptions): string[];
