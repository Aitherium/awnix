import type { SSEEvent } from './client.js';
/**
 * Format an event as a single TRACE-pane line, or null if it isn't a
 * trace-worthy event (answer/token are OUTPUT; heartbeat/keepalive/debug are
 * STATUS-only or silent; tool_call/tool_result are handled by the controller).
 */
export declare function formatTrace(event: SSEEvent): string | null;
/** Short STATUS-bar fragment for an event (the current stage), or null. */
export declare function formatStatus(event: SSEEvent): string | null;
/** Extract {agent, model, effort, tier} updates from an event for the status bar. */
export declare function statusUpdate(event: SSEEvent): {
    agent?: string;
    model?: string;
    effort?: string;
    tier?: string;
};
