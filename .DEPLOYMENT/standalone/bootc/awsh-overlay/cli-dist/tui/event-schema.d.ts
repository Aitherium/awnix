/**
 * Typed structures for the trace timeline: turns, stages, and individual events.
 * Used by timeline.ts to organize and render per-turn telemetry.
 */
import type { SSEEvent } from '../client.js';
/**
 * A tool invocation within a stage, with paired call and result data.
 */
export interface ToolDetail {
    name: string;
    args: Record<string, any>;
    result?: Record<string, any> | string;
    ok: boolean;
    ms?: number;
}
/**
 * Metrics for a stage: token counts, elapsed time, model used, etc.
 */
export interface StageMetrics {
    tokens?: number;
    ms?: number;
    model?: string;
    toolCalls?: number;
    neurons?: number;
    qualityScore?: number;
    cacheWarm?: boolean;
    evictionCount?: number;
    confidence?: number;
    searchQueries?: string[];
}
/**
 * A single event within a trace stage.
 */
export interface TraceEvent {
    raw: SSEEvent;
    type: string;
    text: string;
    severity: 'info' | 'warn' | 'error';
    metadata: Record<string, any>;
    toolDetail?: ToolDetail;
}
/**
 * A stage (context, think, llm, tools, plan, orchestration, verdict, error, other).
 */
export interface TraceStage {
    kind: 'context' | 'think' | 'llm' | 'tools' | 'plan' | 'orchestration' | 'verdict' | 'error' | 'neurons' | 'memory' | 'other';
    title: string;
    events: TraceEvent[];
    status: 'running' | 'done' | 'error';
    metrics: StageMetrics;
    collapsed: boolean;
    repeatCount: number;
}
/**
 * A complete turn's trace data: grouped into stages with metadata.
 */
export interface TraceTurn {
    label: string;
    stages: TraceStage[];
    collapsed: boolean;
    status: 'running' | 'done' | 'error';
    startedAt: number;
    durationMs?: number;
}
/**
 * Schema for events that should be hidden from the trace pane
 * unless verbose mode is enabled (AITHER_TRACE_VERBOSE=1).
 */
export declare const HIDDEN_EVENT_TYPES: Set<string>;
/**
 * Classify an SSE event type into a stage kind.
 */
export declare function classifyEventToStage(eventType: string): 'context' | 'think' | 'llm' | 'tools' | 'plan' | 'orchestration' | 'verdict' | 'error' | 'neurons' | 'memory' | 'other';
/**
 * Extract metrics from an event if present.
 */
export declare function extractMetrics(eventType: string, data: any): StageMetrics;
