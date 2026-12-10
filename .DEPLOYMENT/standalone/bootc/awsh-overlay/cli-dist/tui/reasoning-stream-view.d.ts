/**
 * Pure reasoning overlay renderer for thought SSE events.
 *
 * Renders a compact reasoning panel showing iterations of thought with:
 * - Iteration number and confidence meter
 * - Summary and full reasoning text (wrapped, indented)
 * - Search queries as bullet points
 *
 * All output is SINGLE-CELL-WIDTH glyphs only (no emoji, no wide chars).
 * Pure render function: (data) => string[] with no side effects.
 */
/**
 * A single thought within the reasoning stream, with camelCase field names.
 * Fields correspond to incoming SSE thought event data.
 */
export interface Thought {
    iteration?: number;
    confidence?: number;
    haveEnough?: boolean;
    reasoning?: string;
    summary?: string;
    searchQueries?: string[];
}
/**
 * Parse raw SSE thought data into a Thought interface.
 * Converts snake_case keys to camelCase, tolerant of missing fields.
 */
export declare function parseThought(data: Record<string, any> | null): Thought;
/**
 * Build a reasoning panel overlay from a list of thoughts.
 * Each thought is rendered as a block with iteration, confidence meter, summary,
 * reasoning (wrapped), and search queries.
 *
 * @param thoughts - Array of Thought objects
 * @param width - Terminal width in columns
 * @returns Array of display lines (may include color codes)
 */
export declare function buildReasoningPanel(thoughts: Thought[], width: number): string[];
