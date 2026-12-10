/**
 * `awsh status` -- the three things the owner acts on, in one screen:
 *   1. fleet health counted from the container runtime (fleet-health.ts),
 *   2. the Atlas board (MCP `atlas_board` on the local gateway 127.0.0.1:8182),
 *   3. decision cards waiting on him (harness daemon /decisions), answerable inline.
 *
 * Each source degrades to ONE line naming its remedy; none can blank the others.
 * The old `/status` read Genesis only, which is unreachable from the awnix distro
 * (Genesis publishes no host port), so it printed nothing actionable there.
 */
import type { AtlasBoard } from './atlas-board.js';
import type { FleetHealth } from './fleet-health.js';
export interface CardOption {
    key: string;
    label?: string;
    recommended?: boolean;
}
export interface WaitingCard {
    id: string;
    title?: string;
    urgency?: string;
    options?: CardOption[];
    default_key?: string;
    created_at?: number;
    source?: {
        agent?: string;
    };
}
export interface DailyStatus {
    fleet: FleetHealth | null;
    board: AtlasBoard;
    cards: WaitingCard[] | null;
    cardsError?: string;
}
export interface DailyDeps {
    measureFleet: () => FleetHealth | null;
    fetchBoard: () => Promise<AtlasBoard>;
    fetchCards: () => Promise<WaitingCard[]>;
}
export declare function gatherDaily(deps: DailyDeps): Promise<DailyStatus>;
/** Pure: cards most-urgent first, then oldest first -- the order they are numbered in. */
export declare function orderCards(cards: WaitingCard[]): WaitingCard[];
/** Pure: the numbered card lines (max five shown, then `+N more`). */
export declare function formatCards(cards: WaitingCard[] | null, error?: string, max?: number): string[];
/** Pure: the whole screen. */
export declare function formatDaily(s: DailyStatus): string[];
export interface CardAnswer {
    id: string;
    key: string;
    note: string;
}
/**
 * Pure: `<n|id-prefix> <option> [note...]` -> the card + option to answer, or an error
 * string. `n` is the number `formatCards` printed; the option must be one the card
 * offers (case-insensitive) -- an unknown key is refused, never sent.
 */
export declare function parseCardAnswer(input: string, cards: WaitingCard[]): CardAnswer | string;
