/**
 * Persistent background job listener via /chat/session-events SSE.
 *
 * Connects once at startup and keeps the connection open for the TUI lifetime,
 * auto-reconnecting on drop. Emits typed events (job_started, job_update, job_gate,
 * job_done, heartbeat) as they stream from the server.
 *
 * IMPORTANT: This is background-safe. All listeners are called within try/catch
 * so a rendering fault never crashes the TUI. Listeners can queue work until
 * turn boundaries (check queuedInputs length).
 */
import { GenesisClient } from './client.js';
export interface JobStartedEvent {
    type: 'job_started';
    job_id: string;
    label: string;
    session_id: string;
    ts: number;
}
export interface JobUpdateEvent {
    type: 'job_update';
    job_id: string;
    stage: string;
    status: string;
    session_id: string;
    ts: number;
}
export interface JobGateEvent {
    type: 'job_gate';
    job_id: string;
    gate_id: string;
    gate_type: string;
    question: string;
    session_id: string;
    ts: number;
}
export interface JobDoneEvent {
    type: 'job_done';
    job_id: string;
    status: 'completed' | 'failed';
    result_summary?: string;
    error?: string;
    session_id: string;
    ts: number;
}
export interface HeartbeatEvent {
    type: 'heartbeat';
    ts: number;
}
/**
 * A late, out-of-band continuation of a turn that has ALREADY closed.
 *
 * The grounded pipeline is detached from the turn (the turn ends as soon as the
 * answer is final), so when it finishes and turns out to have done MATERIAL work
 * — tools actually fired, or artifacts were produced — it publishes the delta
 * here instead of holding the chat open for it.
 *
 * It is strictly ADDITIVE: `text` is already the delta vs. what's on screen, and
 * it is rendered as a distinct appended block. It never rewrites the answer the
 * user already read. A reword / near-duplicate is never published at all.
 */
export interface ChatRefinementEvent {
    type: 'chat_refinement';
    session_id: string;
    agent?: string;
    model?: string;
    reason?: string;
    text?: string;
    artifacts?: Array<Record<string, any>>;
    ts: number;
}
export type JobEventType = JobStartedEvent | JobUpdateEvent | JobGateEvent | JobDoneEvent | ChatRefinementEvent | HeartbeatEvent;
export type JobEventListener = (event: JobEventType) => void;
export interface BackgroundJobsListenerOpts {
    client: GenesisClient;
    sessionId: string;
    abortSignal?: AbortSignal;
}
/** Manage a persistent SSE connection to /chat/session-events. */
export declare class BackgroundJobsListener {
    private client;
    private sessionId;
    private abortController;
    private parentAbort;
    private listeners;
    private reconnectTimer;
    private reconnectDelay;
    private maxReconnectDelay;
    private closed;
    constructor(opts: BackgroundJobsListenerOpts);
    /** Register a callback that fires on each job event. */
    onEvent(listener: JobEventListener): void;
    /** Start the background connection. */
    start(): void;
    /** Close the listener and clean up timers. */
    close(): void;
    private connect;
    private streamEvents;
    private parseBlock;
    private emitEvent;
    private scheduleReconnect;
}
