/** True when `point` is an emoji-presentation codepoint that renders two cells wide. */
export declare function isWideEmoji(point: number): boolean;
/** True when `point` composes onto the previous glyph and occupies no cell. */
export declare function isZeroWidthEmoji(point: number): boolean;
/**
 * Wrap neo-blessed's `charWidth` so emoji report 2. `strWidth` delegates to
 * `charWidth`, so both are corrected by this one override. Idempotent, and a
 * failure to patch is non-fatal — a scrambled emoji line is far better than a
 * shell that won't start.
 */
export declare function patchBlessedWideChars(): boolean;
