/**
 * Pure flame-graph overlay renderer for context_flame_graph SSE events.
 *
 * Renders a compact overlay showing per-layer flame bars (width-scaled by
 * execution time or token count) with a header summarizing quality metrics.
 *
 * All output is SINGLE-CELL-WIDTH glyphs only (no emoji, no wide chars).
 * Pure render function: (data) => string[] with no side effects.
 */
/**
 * Input data structure from a context_flame_graph SSE event.
 * All fields are optional for graceful null-handling.
 */
export interface FlameData {
    stages?: Record<string, {
        tokens?: number;
        ms?: number;
        elapsed_ms?: number;
    }> | null;
    layers?: string[] | null;
    neurons_fired?: number;
    quality_score?: number;
    total_tokens?: number;
    cache_warm?: boolean;
    evictions?: number;
    elapsed_ms?: number;
}
/**
 * Build the flame-graph overlay lines for display.
 * Returns an array of rendered lines, each <= width characters (before ANSI).
 *
 * @param data - Flame-graph data from context_flame_graph SSE event
 * @param width - Terminal width in columns
 * @returns Array of display lines (may include color codes)
 */
export declare function buildFlameGraph(data: FlameData | null, width: number): string[];
