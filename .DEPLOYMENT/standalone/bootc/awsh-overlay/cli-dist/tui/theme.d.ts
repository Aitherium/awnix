/**
 * Glyphs: box-drawing characters (single-cell width) with ASCII fallbacks.
 * Detect the terminal at startup: fallback when TERM=dumb or AITHER_ASCII=1.
 */
export type GlyphSet = {
    boxH: string;
    boxV: string;
    boxTL: string;
    boxTR: string;
    boxBL: string;
    boxBR: string;
    boxCross: string;
    boxT: string;
    boxB: string;
    bullet: string;
    circleFilled: string;
    circleEmpty: string;
    diamond: string;
    chevronRight: string;
    chevronDown: string;
    checkmark: string;
    cross: string;
    dot: string;
};
/**
 * Detect the terminal capabilities and return the appropriate glyph set.
 * Fallback to ASCII when TERM=dumb or AITHER_ASCII=1.
 */
export declare function detectGlyphs(): GlyphSet;
/**
 * Assert that all glyph values are single-cell width (for render layout).
 * This is a development helper; call once at startup.
 */
export declare function assertSingleWidth(glyphs: GlyphSet): void;
/**
 * Semantic color palette. Disciplined: one accent family (cyan, brand),
 * status colors (success, error, warn), muted (gray/dim), text (default).
 * Stage-kind coloring uses accent/muted intensity, not different hues.
 */
export declare const COLORS: {
    accent: (s: string) => string;
    success: (s: string) => string;
    error: (s: string) => string;
    warn: (s: string) => string;
    muted: (s: string) => string;
    text: (s: string) => string;
};
/**
 * Layout metrics: indent unit, column widths, truncation lengths.
 */
export declare const LAYOUT: {
    indentUnit: number;
    metricGutterWidth: number;
    labelTruncateWidth: number;
    jsonCapBytes: number;
    tracePaneMinWidth: number;
};
export type GlyphProvider = ReturnType<typeof detectGlyphs>;
