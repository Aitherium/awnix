/**
 * Typed HTTP client for the harness daemon's AitherAeon room API.
 *
 * The room is where every agent surface becomes visible at once: Claude Code tabs,
 * adk agent loops, sovereign Aither agents, the SixPillarsKernel tick and Flux, all
 * on one ordered stream with every event filed under one of the six pillars.
 *
 * Mirrors sessions-client.ts deliberately — same bearer resolution, same api()
 * helper shape, same "return a degraded result rather than throw" posture. Two
 * clients for one daemon that disagree about how to reach it is how a working
 * daemon starts looking broken.
 *
 * The pillar vocabulary is NOT redeclared here. It comes from
 * aither-events.generated.ts, which is generated from AitherEventSpine.py and gated
 * by check_event_protocol_parity.py (AE004) — a hand-copied lane list would drift
 * from the producers silently, and a lane that silently stops matching its producer
 * renders empty, which is indistinguishable from "nothing happened".
 */
import { type AitherEvent, type Pillar } from './aither-events.generated.js';
export interface RoomParticipant {
    kind: string;
    id: string;
    name: string;
    events: number;
    idle_seconds: number;
    active: boolean;
}
export interface RoomInfo {
    id: string;
    title: string;
    last_seq: number;
    participants: RoomParticipant[];
    pillars: Record<string, number>;
    transcript: string;
}
export interface RoomEvents {
    events: AitherEvent[];
    last_seq: number;
    pillars: Record<string, number>;
}
/** What the view needs, plus an honest degraded flag. */
export interface RoomSnapshot {
    ok: boolean;
    /** Why the room is unavailable. Rendered verbatim — never a blank room. */
    reason: string;
    info: RoomInfo | null;
    events: AitherEvent[];
    lastSeq: number;
}
export declare function getRoom(room?: string): Promise<RoomInfo>;
export declare function getRoomEvents(room?: string, since?: number, limit?: number): Promise<RoomEvents>;
/**
 * One poll for everything the view needs.
 *
 * Fails SOFT and SAYS SO: a daemon that is down yields ok=false with the reason,
 * never an empty-but-successful-looking snapshot. An empty room and an unreachable
 * room look identical on screen unless one of them is labelled, and "no agents are
 * working" is exactly the wrong thing to tell someone whose agents are all working.
 */
export declare function fetchRoomSnapshot(room?: string, since?: number): Promise<RoomSnapshot>;
/**
 * Bucket events into the six pillar lanes.
 *
 * Events with `pillar === null` are the CONVERSATION SURFACE (answer tokens,
 * keepalives, lifecycle) and are returned separately rather than forced into a lane.
 * Putting unknown events in a lane is how a lane stops meaning anything.
 */
export declare function bucketByPillar(events: AitherEvent[]): {
    lanes: Record<Pillar, AitherEvent[]>;
    surface: AitherEvent[];
};
/**
 * One-line label for an event row: the tool, file, prompt or text if present.
 *
 * Collapses ALL whitespace, including newlines. Real payloads carry multi-line text
 * — a pasted prompt, a hook message, a command with a heredoc — and a raw `\n` here
 * breaks out of its lane and corrupts every row below it, because the view lays out
 * one event per line. Measured against live Claude Code traffic: a two-line prompt
 * split one lane into two mis-indented rows.
 */
export declare function eventDetail(ev: AitherEvent): string;
/** "3 agents · 2 active · 41 events" — a roster summary for the footer. */
export declare function summarizeRoom(info: RoomInfo | null): string;
