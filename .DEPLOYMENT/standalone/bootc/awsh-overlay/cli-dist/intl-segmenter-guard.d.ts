/**
 * intl-segmenter-guard.ts -- keep awsh alive on a node whose Intl.Segmenter is missing
 * or crashes. MUST be the first import of main.ts: ESM evaluates imports in order, and
 * string-width (via ora) runs `new Intl.Segmenter()` at module load.
 *
 * Measured 2026-11-09: EL9's nodejs-20.20.2 module build SEGFAULTS (exit 139) on
 * `new Intl.Segmenter('en')` in a WSL2 guest, so awsh died before its first prompt. A
 * segfault cannot be caught in-process, so "feature-detect" here means: probe the
 * constructor in a CHILD node once, cache the verdict per (node binary, version,
 * kernel), and when the child dies install a small pure-JS segmenter BEFORE any
 * dependency touches the native one. Width math then stays correct for ASCII, combining
 * marks, ZWJ emoji and flags -- the cases a terminal prompt actually shows.
 *
 * AWSH_INTL_SEGMENTER=native skips the probe; =polyfill forces the fallback.
 */
type Granularity = 'grapheme' | 'word' | 'sentence';
interface SegmentData {
    segment: string;
    index: number;
    input: string;
    isWordLike?: boolean;
}
/** Split `input` into approximate extended grapheme clusters (UAX #29 subset: CR LF,
 *  combining marks, variation selectors, skin-tone modifiers, tag sequences, ZWJ
 *  sequences, regional-indicator pairs). */
export declare function graphemeClusters(input: string): string[];
/** A minimal stand-in for Intl.Segmenter: same constructor, segment(), containing(),
 *  resolvedOptions() and supportedLocalesOf() shapes. */
export declare class FallbackSegmenter {
    #private;
    constructor(locales?: string | string[], options?: {
        granularity?: Granularity;
    });
    static supportedLocalesOf(locales?: string | string[]): string[];
    resolvedOptions(): {
        locale: string;
        granularity: Granularity;
    };
    segment(input: unknown): Iterable<SegmentData> & {
        containing(index?: number): SegmentData | undefined;
    };
}
/** What the child node runs: construct, segment, count -- what string-width does. */
export declare const SEGMENTER_PROBE: string;
export interface ProbeResult {
    ok: boolean;
    status: number | null;
    signal: string | null;
}
export type SegmenterDecision = {
    use: 'native';
    reason: string;
} | {
    use: 'polyfill';
    reason: string;
};
/** Pure decision. `probe` is only called when nothing else decides. */
export declare function decideSegmenter(opts: {
    env: NodeJS.ProcessEnv;
    hasNative: boolean;
    isBun: boolean;
    probe: () => ProbeResult;
}): SegmenterDecision;
/** Install the fallback onto the global Intl. Returns true when it was installed. */
export declare function installSegmenterFallback(target?: typeof Intl): boolean;
export declare const segmenterDecision: SegmenterDecision;
export {};
