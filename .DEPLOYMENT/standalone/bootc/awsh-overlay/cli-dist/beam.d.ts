/**
 * The attention beam: WHICH ask is waiting on the owner, on one line, at the top.
 *
 * Owner, 2026-10-28: "I need to have multiplexed information and also have it
 * compressed into a laser beam right in front of my eyes." And of the status line
 * that showed `inbox 129 (14d)`: "why is the claude code status still so useless
 * and not properly getting my attention on this shit across all sessions?"
 *
 * The failure it fixes, measured that day: an approval card (publish the Election
 * Day brief) was raised and could not be found — #29 of 132 open cards, because
 * the ranker broke ties OLDEST first, and eight "Claude Code needs you" cards from
 * sessions that had ended days earlier sat pinned above everything real.
 *
 * This module is the pure half (rank + format), shared by the status bar and its
 * tests. The IO half lives in decisions-client.ts; the wiring in repl-tui.ts.
 */
export interface BeamOption {
    key: string;
    label?: string;
}
export interface BeamCard {
    id: string;
    title: string;
    kind: string;
    urgency: string;
    createdAt: number;
    options?: BeamOption[];
    /** `cc-waiting:<session>:<stamp>` for a Claude Code "needs you" card. */
    dedupeKey?: string;
    /** `source.session_id` — the Claude session a needs-you card belongs to. */
    sourceSessionId?: string;
}
/** An ask is NEW for a day; after that it is counted, never headlined. */
export declare const FRESH_SECONDS: number;
/** How many asks the beam names when there is room. */
export declare const BEAM_MAX = 3;
/** A card that WAITS on a person: it offers choices, or it is a secret/lock. */
export declare function isAsk(card: BeamCard): boolean;
export declare function ageSeconds(card: BeamCard, nowSec: number): number;
/**
 * A "Claude Code needs you" card counts only while its session is alive and not
 * busy. Its resolve hook fires when the owner next types in THAT session, so a
 * session that ended while waiting leaves a card open forever — eight of them,
 * up to 13 days old, on 2026-10-28.
 *
 * `liveSessionIds` is null when liveness is unknown (not measured): then every
 * card counts. That direction is deliberate: an unknown must not hide a real ask.
 */
export declare function stillWaiting(card: BeamCard, liveSessionIds: ReadonlySet<string> | null): boolean;
/** credential/blocked first, then urgency, then NEWEST first (the 2026-10-28 fix). */
export declare function askRank(card: BeamCard, nowSec: number): [number, number, number, string];
export interface Beam {
    /** Asks raised in the last day, ranked; the head of this is "what needs you now". */
    fresh: BeamCard[];
    /** Every ask still waiting (fresh or not). */
    open: number;
    /** The oldest waiting ask, in seconds — the count line's age. */
    oldestAge: number;
}
export declare function rankBeam(cards: readonly BeamCard[], nowSec: number, liveSessionIds?: ReadonlySet<string> | null): Beam;
/** RED means "now": a fresh ask that is critical/high, a credential, or a lock. */
export declare function isHot(card: BeamCard): boolean;
/** Coarse age, the same shapes the status line uses: 42s / 7m / 3h / 2d. */
export declare function fmtAge(seconds: number): string;
export interface BeamSegment {
    key: string;
    text: string;
    plain: string;
}
/** Painting is injected so this module stays pure (and testable without chalk). */
export interface BeamPaint {
    red: (s: string) => string;
    amber: (s: string) => string;
    dim: (s: string) => string;
    bold: (s: string) => string;
}
/** The verb that turns a card id into an instruction: a lock is something to RUN,
 *  everything else is something to ANSWER. The bar used to name the ask and stop,
 *  leaving the reader to remember that `d-ts7e` meant `/decide d-ts7e` (doctrine
 *  law 1: lead with the next action, measured 2026-11-01). */
export declare function beamVerb(card: BeamCard): 'run' | 'answer';
/**
 * The bar segments for a beam: one clickable segment per named ask, then a count.
 *
 * Each named ask is `id age title`; a click on it hands `decision:<id>` to the
 * TUI, which opens that card. `width` is the beam's budget on the bar: titles are
 * shortened until the segments fit, and asks that cannot be shown become part of
 * the count — never silently dropped (the bar is one row; overflow would clip the
 * segments after it, which is how the old HUD lost its right edge).
 */
export declare function formatBeam(beam: Beam, nowSec: number, width: number, paint?: BeamPaint): BeamSegment[];
/**
 * The face Aither makes when something needs the owner: 'curious' — head up,
 * looking at you — while a HOT ask is fresh, null otherwise.
 *
 * The avatar is Aither's, not the owner's, so this is her noticing, not an
 * alarm. It is edge-triggered by the caller: a poll every few seconds must not
 * re-fire it, and must not fight AitherSense, which owns her mood the rest of
 * the time.
 */
export declare function beamEmotion(beam: Beam): 'curious' | null;
/** The card's answer options as one line, for the viewer opened from the bar. */
export declare function formatOptions(card: BeamCard): string;
