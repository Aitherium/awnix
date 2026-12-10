import type { Affect } from './affect.js';
/**
 * Affect may include optional backend fields beyond the core schema.
 * These represent additional emotional/cognitive dimensions.
 */
/**
 * The Affect interface from our module already includes all these fields,
 * so we can use it directly as our metrics interface.
 */
export type AffectWithMetrics = Affect;
/**
 * Build the AitherSense panel: title, metrics grid, dominant sensation, prompt modifier.
 * Ensures every line fits within `width` columns (strip ANSI for measurement).
 * Returns an empty-graceful message when affect is null.
 */
export declare function buildAffectPanel(affect: AffectWithMetrics | null, width: number): string[];
