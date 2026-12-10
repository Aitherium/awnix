import { type TraceStage } from './event-schema.js';
import type { SSEEvent } from '../client.js';
export interface TimelineRenderResult {
    lines: string[];
    rowToNodeMap: Map<number, {
        type: 'tool' | 'stage' | 'turn';
        data: any;
    }>;
}
export declare class TimelineRenderer {
    private glyphs;
    private verbose;
    private currentTurn;
    private turns;
    private eventSequenceNum;
    private lastEventType;
    private lastStageKind;
    private stagesCollapsed;
    constructor();
    /**
     * Start a new turn with a user-provided label (e.g. clipped user message).
     */
    startTurn(label: string): void;
    /** The current (running) turn's stages — for the pipeline animator strip. */
    currentStages(): TraceStage[];
    /** The current turn's status (running/done/error) — for the avatar face. */
    currentStatus(): 'running' | 'done' | 'error' | null;
    /**
     * Toggle all stages between collapsed and expanded.
     */
    toggleAllStages(): void;
    /**
     * Ingest an SSE event, classify it into a stage, and update internal state.
     */
    ingest(event: SSEEvent): void;
    /**
     * Render the trace pane: return lines + row→node mapping for click handlers.
     * `now` drives the live elapsed readout on the running turn (defaults to
     * Date.now(); tests pass a fixed clock).
     */
    render(width: number, now?: number): TimelineRenderResult;
    /**
     * Render a single turn with its stages.
     */
    private renderTurn;
    /**
     * Render a single stage with its events.
     */
    private renderStage;
    /**
     * Format an SSE event into a trace line.
     * Returns null if the event should be skipped.
     */
    private formatEventLine;
    /**
     * Return a title string for a stage kind.
     */
    private titleForStageKind;
    /**
     * Return an icon for a stage kind.
     */
    private iconForStageKind;
    /**
     * Format metrics into a right-aligned gutter string.
     */
    private formatMetrics;
    /** Render a millisecond duration compactly: raw ms under 10s, seconds above. */
    private fmtDuration;
}
/**
 * Factory function.
 */
export declare function createTimeline(): TimelineRenderer;
