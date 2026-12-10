/**
 * status-bar-fit.ts — the status row's WIDTH contract.
 *
 * Measured 2026-11-01 from the owner's awsh screenshot: the top row crammed
 * `AI | d-kbjd 30m Enter X402_RECEIVE_ADDRESS_SOLANA | d-ec8a 33m E: is still below
 * its required free space after the reclaim playbook | (+25, 130 open) | adk-daemon up |
 * 1/11 | $0.00/24h | portrait` into one red line and ran off the right edge. What the
 * eye saw was red noise; the one thing that mattered (a waiting ask) was clipped away.
 *
 * So the bar keeps a PREFIX that fits and COUNTS what it could not show — the doctrine's
 * law 4 (cap presentation, never data): nothing is silently truncated, the brand never
 * scrolls away, and `+3` is a promise that three more exist.
 *
 * Width is counted by scanning for ESC, never by a regex: this file is edited through
 * shells as often as an editor, and a literal ESC or a backslash class survives one and
 * not the other (renderer.ts carries the same rule for the same reason).
 */
/** The columns one ` · ` separator costs — the bar's only separator. */
export declare const VISIBLE_WIDTH = 3;
/** Printable width of a string, ignoring colour escapes. */
export declare function visibleWidth(s: string): number;
/**
 * Keep the segments that FIT, drop the rest from the tail, and say how many went.
 *
 * The first segment is the brand and is always kept: its position is how the row is
 * recognised at a glance, so a bar whose left edge moves is a bar nobody can skim.
 * Everything after it is added only while the running width stays inside `columns`.
 */
export declare function fitSegments<T extends {
    key: string;
    plain: string;
    text?: string;
}>(segs: readonly T[], columns: number, sep?: string): {
    kept: T[];
    hidden: number;
};
export declare function fitText(text: string, columns: number): string;
