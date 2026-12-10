/**
 * A block sparkline: one ▁-█ glyph per value. Compact, exact per-sample.
 * Good for short series (per-source token counts, iteration confidences).
 */
export declare function renderSparkline(values: number[], min?: number, max?: number): string;
/**
 * A braille sparkline packing `2 × width` samples into `width` cells — twice
 * the horizontal density of the block sparkline. Ideal for token-throughput
 * history where you want a lot of samples in a narrow gutter.
 */
export declare function renderBrailleSparkline(values: number[], width: number, min?: number, max?: number): string;
/**
 * A horizontal filled bar of `width` cells representing `value/total`, with
 * sub-cell precision via the block-element glyphs. Returns exactly `width`
 * columns (space-padded), so bars in a column align.
 */
export declare function renderBar(value: number, total: number, width: number): string;
/**
 * A labelled "flame" row: `label` (left, padded to labelWidth) + a bar sized to
 * value/total + a right-hand annotation (e.g. "712ms"). The whole thing fits in
 * `width` columns. Colour is applied by the caller.
 */
export declare function renderFlameBar(label: string, value: number, total: number, width: number, annotation?: string, labelWidth?: number): string;
/**
 * A confidence/percentage meter: [██████▒▒▒▒] with a right-hand percentage.
 * `score` is 0..1. Filled cells use the block char; empty cells use a light
 * shade so the track is always visible.
 */
export declare function renderMeter(score: number, width?: number): string;
/**
 * Colour a bar/meter string by magnitude on a cool→hot ramp
 * (dim → cyan → green → yellow → red). Used for flame layers + confidence.
 */
export declare function heat(fraction: number, s: string): string;
