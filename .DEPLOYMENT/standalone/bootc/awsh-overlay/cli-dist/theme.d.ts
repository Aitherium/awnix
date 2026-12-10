/**
 * AitherShell design system — ONE visual language for every surface.
 *
 * Why this file exists: the boot header (status-banner.ts) had already moved to a
 * modern language (forced 24-bit truecolor, an electric-blue→cyan gradient
 * wordmark, hairline rules, violet accents) while renderer.ts still drew a flat
 * cyan ASCII box with `UP:`/`DN:` caps. Two languages in one shell is what makes
 * it read as dated/inconsistent, so the palette + primitives live HERE and every
 * surface imports them.
 *
 * The 11-theme system (dark-glass, midnight-ocean, neon-cyberpunk, etc.) defines
 * accent, status colors (ok/warn/bad), text, rule, and muted for each theme.
 * Truecolor is FORCED (chalk under-detects in some pipes); `plain()` degrades
 * gracefully when colour is genuinely unavailable.
 */
/** Forced 24-bit truecolor. Windows Terminal renders real 38;2;r;g;b.
 *  NOT `new Chalk({level:3})`: under this package's module resolution the named
 *  `Chalk` export resolves as a TYPE only, so constructing it is a compile error.
 *  Setting `.level` on the default instance forces truecolor identically and works
 *  across chalk majors (v4 exposes `chalk.Instance`, v5 the `Chalk` class). */
export declare const TC: import("chalk").ChalkInstance;
/** Is real colour available (respects NO_COLOR / dumb terminals / pipes)? */
export declare const COLOR_OK: boolean;
/** Should we emit cursor-movement ANSI (clear-line, reprint)? Only on a TTY —
 *  piped/headless output must stay byte-clean for `aither -p ... | jq`. */
export declare const TTY: boolean;
export interface ThemePalette {
    accent: [number, number, number];
    accentAlt: [number, number, number];
    blue: [number, number, number];
    cyan: [number, number, number];
    text: [number, number, number];
    textMuted: [number, number, number];
    rule: [number, number, number];
    ok: [number, number, number];
    warn: [number, number, number];
    bad: [number, number, number];
}
/** Get current theme (defaults to dark-glass) */
export declare function getTheme(themeId?: string): ThemePalette;
/** Set active theme (persisted to env var for child processes) */
export declare let activeTheme: string;
export declare function setTheme(themeId: string): void;
/** Current theme palette (default dark-glass) */
export declare const C: ThemePalette;
export declare function accent(s: string): string;
export declare function accentAlt(s: string): string;
export declare function violet(s: string): string;
export declare function ok(s: string): string;
export declare function warn(s: string): string;
export declare function bad(s: string): string;
export declare function ruleColor(s: string): string;
export declare const muted: (s: string) => string;
export declare const dim: (s: string) => string;
/** Interpolate gradient across a string (start → end of current theme) */
export declare function gradient(s: string): string;
/** The letter-spaced gradient wordmark, in bracket chrome. */
export declare function wordmark(text?: string): string;
/** A hairline rule that scales with the terminal, with end caps. */
export declare function rule(fraction?: number, min?: number, max?: number): string;
/** Status dot — replaces the old `UP:` / `DN:` caps with a glyph the eye parses
 *  instantly (● healthy, ○ degraded). */
export declare function dot(up: boolean): string;
/** Join metadata with the house separator. */
export declare function metaJoin(parts: (string | null | undefined)[]): string;
/** Glyphs — one set, so every surface speaks the same shorthand. */
export declare const G: {
    answer: string;
    continue: string;
    refine: string;
    step: string;
    agent: string;
    next: string;
};
/** Clear the current line — ONLY on a TTY, so piped output stays clean. */
export declare function clearLine(): string;
