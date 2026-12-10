export interface ChatFormatterOpts {
    paneWidth?: number;
}
export interface FormattedTurn {
    header: string;
    body: string[];
    footer: string;
    followups: string[];
}
/**
 * If `text` is exactly one markdown fence wrapping the whole reply, return its
 * inner lines byte-for-byte; otherwise return `text` unchanged.
 *
 * Measured 2026-09-12. A model reply that IS one fenced block is usually a
 * COMMAND the user is meant to copy, so it must survive verbatim — never
 * reflowed, never summarised, never re-indented. Callers that only render (the
 * omnibox stdout write, job previews) use this to drop the delimiters without
 * touching the body.
 */
export declare function stripWrappingFence(text: string): string;
/**
 * Drop every fence DELIMITER line, keeping the bodies and every other line.
 *
 * For raw printers that show text verbatim and never render markdown -- job
 * output, an inline preview -- where a delimiter is pure noise the model wrote
 * for a renderer that is not present.
 *
 * Deliberately NOT `stripWrappingFence`: that one only fires when the WHOLE
 * text is a single fence, and job output routinely carries trace lines above
 * the block, so it stripped nothing at all there. Measured on the built dist --
 * the delimiters were still emitted, which is exactly the inert-fix shape.
 */
export declare function stripFenceDelimiters(text: string): string;
export declare class ChatFormatter {
    private paneWidth;
    constructor(opts?: ChatFormatterOpts);
    /**
     * Track the live OUTPUT pane inner width. MUST be kept in sync with the pane
     * (initial + on resize) — a stale width wider than the pane makes blessed's
     * own wrap:true re-wrap every line into ragged orphan lines.
     */
    setPaneWidth(width: number): void;
    /**
     * Format an answer with markdown rendering and line reflow.
     *
     * Fenced runs are rendered on their own path and never enter the inline
     * markdown passes or the word-wrapper — see `splitFences`.
     */
    formatAnswer(content: string): string[];
    /** Bold / inline-code / heading passes. NEVER applied inside a fence. */
    private inlineMarkdown;
    /**
     * Emit preformatted text verbatim: margin added, content untouched.
     *
     * Deliberately NOT width-wrapped. A fenced block is a command the user
     * copies, so reflowing it would change what they run — the one thing worse
     * than a long line. The pane's own wrap handles the display.
     */
    private emitPreformatted;
    /** Visible column count — strip ANSI SGR escapes so invisible color codes
     *  don't inflate the measured width and wrap lines early. */
    private visibleLen;
    /**
     * Reflow text to pane width, respecting word boundaries.
     * Leaves 2-column margin on left for visual breathing room.
     */
    private reflowText;
    /**
     * Format a turn frame: header, answer body, footer, follow-ups.
     * Ensures proper spacing to prevent collision with metadata.
     */
    formatTurn(userInput: string, answer: string, metadata: {
        agent?: string;
        model?: string;
        tokensUsed?: number;
        durationMs?: number;
    }): FormattedTurn;
    /**
     * Format follow-up chips.
     */
    formatFollowups(followups: string[]): string[];
}
/**
 * Factory function.
 */
export declare function createChatFormatter(opts?: ChatFormatterOpts): ChatFormatter;
