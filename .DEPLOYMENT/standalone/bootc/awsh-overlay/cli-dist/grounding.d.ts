/**
 * grounding.ts — the platform context every awsh turn carries.
 *
 * Measured 2026-11-16 (owner screenshots, 20:41-21:07): awsh answered "status of
 * darkmatter demo?" with "run docker ps / kubectl", called DarkMatter "not a widely
 * recognized engine… maybe Dark Souls", said "no email tool is connected" and "No" to
 * "are you connected to discord?". Two causes: the turn went to the bare edge gateway
 * (no tools; fixed in backend-resolver.ts), and nothing told the model who it works for,
 * what his products are, or which platform tool answers which question. Even on the
 * local agent daemon (68 platform tools) it searched with an empty query and gave up.
 *
 * This module is that missing context:
 *   - PLATFORM_CONTEXT: the AitherOS platform context, its components, and the rules
 *     (call a tool, never tell the user to run docker/kubectl, "I don't know" + a tool call beats a guess).
 *   - routeHint(message): a deterministic first-tool hint for common operator questions.
 *     Pure; the regression tests pin the exact prompts.
 *   - liveSnapshot(): loopback probes (DarkMatter :8799, daemon :9001, harness :8362,
 *     gateway :8182, awdesk :47931), cached, so a status question has real facts even
 *     before the first tool call.
 *   - recallFor(message): `awm recall` for the active user's scope, bounded; late answers
 *     land on the next turn instead of stalling this one.
 *
 * AWSH_GROUNDING=0 turns all of it off (a pack that wants a blank model).
 */
export declare const PLATFORM_CONTEXT: string;
export interface RouteHint {
    /** Short id for tests/telemetry: darkmatter | mail | discord | capabilities | fleet | memory | desk | workspace | harness */
    topic: string;
    /** The gateway/daemon tool names to try first, best first. */
    tools: string[];
    /** One instruction line appended to this turn's system additions. */
    line: string;
}
/** The first-tool hint for a message, or null for chit-chat. Pure. */
export declare function routeHint(message: string): RouteHint | null;
export interface ProbeTarget {
    name: string;
    url: string;
}
export declare const LIVE_TARGETS: ProbeTarget[];
/** Format probe results as one system block. Pure. */
export declare function formatSnapshot(rows: {
    name: string;
    up: boolean;
    detail?: string;
}[], at: Date): string;
/** Cached loopback probes. Never throws; '' when every probe failed to run. */
export declare function liveSnapshot(targets?: ProbeTarget[], timeoutMs?: number): Promise<string>;
/** The owner's awm scope: AWM_USER, else the signed-in user's first name, lowercased. Pure. */
export declare function awmScope(env: NodeJS.ProcessEnv, authUser?: string | null): string | null;
/** Keep only the fact lines from `awm recall` output (they start with a [score]). Pure. */
export declare function parseRecall(stdout: string, max?: number): string[];
/** Recall for this message, waiting at most `waitMs`; the full run keeps going (up to
 *  `runMs`) and its result is cached for the next turn on the same topic. */
export declare function recallFor(message: string, scope: string | null, waitMs?: number, runMs?: number): Promise<string[]>;
export interface GroundingInput {
    message: string;
    user?: string | null;
    workspace?: string | null;
    snapshot?: string;
    recall?: string[];
}
/** The system additions for one turn, in a stable order (static context first so the
 *  backend's prompt cache keeps it). Pure. */
export declare function buildGrounding(i: GroundingInput): string[];
/** On unless AWSH_GROUNDING=0. Off by default under `node --test` (NODE_TEST_CONTEXT),
 *  so unit tests never spawn awm or probe loopback; AWSH_GROUNDING=1 forces it on. */
export declare function groundingEnabled(env?: NodeJS.ProcessEnv): boolean;
/** Everything for one turn, bounded (~2.5 s worst case, usually the cached snapshot). Never throws. */
export declare function groundingForTurn(message: string, opts?: {
    user?: string | null;
    workspace?: string | null;
}): Promise<string[]>;
