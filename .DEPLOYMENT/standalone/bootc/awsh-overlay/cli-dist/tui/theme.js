/**
 * Design tokens for the AitherShell TUI rendering layer.
 *
 * Single-cell-width glyphs only (box-drawing + ASCII fallbacks). Disciplined
 * palette (one accent family, status colors only). The signature element is the
 * per-turn live timeline tree in the trace pane — this enables quiet, elegant design.
 */
import chalk from 'chalk';
const UNICODE_GLYPHS = {
    boxH: '─',
    boxV: '│',
    boxTL: '╭',
    boxTR: '╮',
    boxBL: '╰',
    boxBR: '╯',
    boxCross: '┼',
    boxT: '├',
    boxB: '┤',
    bullet: '●',
    circleFilled: '●',
    circleEmpty: '○',
    diamond: '◆',
    chevronRight: '▸',
    chevronDown: '▾',
    checkmark: '✓',
    cross: '✗',
    dot: '·',
};
const ASCII_GLYPHS = {
    boxH: '-',
    boxV: '|',
    boxTL: '+',
    boxTR: '+',
    boxBL: '+',
    boxBR: '+',
    boxCross: '+',
    boxT: '|',
    boxB: '|',
    bullet: '*',
    circleFilled: '*',
    circleEmpty: 'o',
    diamond: 'x',
    chevronRight: '>',
    chevronDown: 'v',
    checkmark: '*',
    cross: 'x',
    dot: '.',
};
/**
 * Detect the terminal capabilities and return the appropriate glyph set.
 * Fallback to ASCII when TERM=dumb or AITHER_ASCII=1.
 */
export function detectGlyphs() {
    if (process.env.AITHER_ASCII === '1')
        return ASCII_GLYPHS;
    if (process.env.TERM === 'dumb')
        return ASCII_GLYPHS;
    // Assume Unicode capable; fallback gracefully if output looks broken
    return UNICODE_GLYPHS;
}
/**
 * Assert that all glyph values are single-cell width (for render layout).
 * This is a development helper; call once at startup.
 */
export function assertSingleWidth(glyphs) {
    for (const [key, ch] of Object.entries(glyphs)) {
        // Rough single-cell check: most box-drawing + ASCII are 1 column.
        // Emoji/double-width would be 2+. This is a sanity check only.
        if (ch.length > 1 && !ASCII_GLYPHS[key]?.includes(ch)) {
            const w = process.stdout.getWindowSize?.()?.[0] ?? 0;
            if (w > 0) { /* width check would require external lib */ }
            console.warn(`⚠ glyph "${key}" may be multi-width: "${ch}"`);
        }
    }
}
/**
 * Semantic color palette. Disciplined: one accent family (cyan, brand),
 * status colors (success, error, warn), muted (gray/dim), text (default).
 * Stage-kind coloring uses accent/muted intensity, not different hues.
 */
export const COLORS = {
    accent: (s) => chalk.cyan(s), // brand identity
    success: (s) => chalk.green(s), // ✓ done, ok
    error: (s) => chalk.red(s), // ✗ error, failed
    warn: (s) => chalk.yellow(s), // ⚠ warning, attention
    muted: (s) => chalk.dim(s), // dimmed, secondary
    text: (s) => s, // default
};
/**
 * Layout metrics: indent unit, column widths, truncation lengths.
 */
export const LAYOUT = {
    indentUnit: 2, // 2 spaces per nesting level
    metricGutterWidth: 24, // right-aligned metrics column (e.g. "· 234 tok · 1.5s")
    labelTruncateWidth: 50, // truncate stage labels to this many chars + "…"
    jsonCapBytes: 5120, // cap tool JSON display to 5KB each (args + result)
    tracePaneMinWidth: 30, // don't render trace if narrower than this
};
