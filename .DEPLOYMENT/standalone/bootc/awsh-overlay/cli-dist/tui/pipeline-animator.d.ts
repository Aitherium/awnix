/**
 * Animated agent-loop strip renderer for the trace pane.
 * Shows the current pipeline stages with live spinner, status glyphs, and optional flame bars.
 *
 * Pure render function: stages + width + frame → string[].
 * Single-cell glyphs only; deterministic animation based on frame number.
 */
import type { TraceStage } from './event-schema.js';
/**
 * Render the pipeline animator: 1-2 lines showing the agent-loop stages.
 *
 * Line 1: horizontal stage strip in canonical order, only present stages.
 *         Status glyph + short label joined by " -> ".
 *         Active (last running) stage coloured with accent.
 *
 * Line 2: (only if width >= 24) flame bars showing per-stage timing.
 *
 * @param stages array of pipeline stages
 * @param width available terminal width
 * @param frame animation frame number (for spinner)
 * @returns array of rendered lines (1-2 elements)
 */
export declare function renderPipeline(stages: TraceStage[], width: number, frame: number): string[];
