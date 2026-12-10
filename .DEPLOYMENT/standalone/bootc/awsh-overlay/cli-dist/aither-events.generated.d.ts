/**
 * AitherEvent v1 — GENERATED FILE, DO NOT EDIT BY HAND.
 *
 * Source of truth: AitherOS/lib/core/AitherEventSpine.py
 * Regenerate:      python AitherOS/dev/tools/gen_event_protocol_ts.py
 *
 * Editing this file is pointless: check_event_protocol_parity.py (AE004) re-runs the
 * generator and fails the build if this file differs from its output.
 */
export declare const PROTOCOL_VERSION = 1;
/** The six engines. Every cognition event lands in exactly one lane. */
export type Pillar = 'intent' | 'context' | 'reasoning' | 'orchestration' | 'learning' | 'automation';
/** Lane order for rendering — matches the cognitive cycle, not the alphabet. */
export declare const PILLARS: Pillar[];
/** Which service level produced the event. `host` survives a wedged Docker. */
export type Tier = 'host' | 'fleet';
export type ActorKind = 'human' | 'claude_code' | 'adk_agent' | 'sovereign' | 'kernel' | 'service' | 'acp' | 'a2a';
export interface Actor {
    kind: ActorKind;
    id: string;
    name: string;
}
export interface AitherEvent {
    v: number;
    id: string;
    /** Assigned by the sink, never the producer. 0 means 'not yet stamped'. */
    seq: number;
    ts: number;
    room: string;
    session: string;
    actor: Actor;
    /** null for conversation-surface events (tokens, keepalives, lifecycle). */
    pillar: Pillar | null;
    tier: Tier;
    type: string;
    stage: string;
    payload: Record<string, unknown>;
    correlation_id: string;
    causation_id: string;
}
/** Shell trace event type -> pillar. Mirrors formatters.ts case labels. */
export declare const SHELL_EVENT_PILLARS: Record<string, Pillar>;
/** FluxEmitter EventType value -> pillar. Partial by design; see the Python doc. */
export declare const FLUX_PILLARS: Record<string, Pillar>;
/** SixPillarsKernel tick phase -> pillar. P5 is 'Creation' there, Automation here. */
export declare const KERNEL_PHASE_PILLARS: Record<string, Pillar>;
/** Conversation surface, not cognition — rendered in the output pane. */
export declare const SHELL_SURFACE_EVENTS: ReadonlySet<string>;
/**
 * Resolve a pillar for a shell event type or a Flux code.
 *
 * Returns null for surface events and anything unrecognised. Callers must treat
 * null as 'output pane', never as a default lane — putting unknown events in a
 * lane is how a lane stops meaning anything.
 */
export declare function pillarFor(eventType: string): Pillar | null;
/** True when this shell event type has been deliberately placed (AE001). */
export declare function isClassified(eventType: string): boolean;
