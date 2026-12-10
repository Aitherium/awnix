/**
 * AitherAeon room view — the six pillars, live, in one pane.
 *
 * This is the payoff of the event spine. AitherShell has always been able to RENDER
 * cognition — neuron activity, reasoning streams, MCTS iterations, context flame
 * graphs — but only for a genesis `/chat/stream` turn. Everything else the platform
 * thought (a Claude Code tab, an adk agent loop, the kernel tick, Flux) emitted into
 * nothing anyone could watch. The room merges them all onto one ordered stream, and
 * this view lays that stream out as six lanes so the pillars are a thing you can
 * SEE rather than a diagram in a doc.
 *
 * Pure render function following the TUI view seam: (snapshot, width) → string[].
 * No I/O, no blessed types — same shape as sessions-view.ts, so it drops into the
 * existing screen without touching the framework. (A TUI rewrite was already
 * considered and rejected; this is a view.)
 *
 * The lane vocabulary comes from aither-events.generated.ts, which is generated from
 * AitherEventSpine.py and gated by AE004. It is never hand-listed here.
 */
import { type RoomSnapshot } from '../room-client.js';
/**
 * Build the room panel.
 *
 * Layout:
 *   - Header with room id and tier mix
 *   - DEGRADED banner when the daemon is unreachable (never a silently empty room)
 *   - Six lanes, each with a count and the most recent rows
 *   - Conversation surface (pillar-less events) in its own section
 *   - Footer: participant roster summary
 *
 * @param snapshot  result of fetchRoomSnapshot()
 * @param width     pane width in columns
 * @param perLane   max rows to show per lane (most recent last)
 */
export declare function buildRoomPanel(snapshot: RoomSnapshot, width: number, perLane?: number): string[];
