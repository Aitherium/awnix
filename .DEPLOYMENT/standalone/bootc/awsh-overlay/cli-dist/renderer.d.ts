/**
 * Terminal renderer — banners, streaming tokens, markdown, tables.
 */
import type { SSEEvent } from './client.js';
export declare const TRACE_FULL: boolean;
/** Wrap text in an OSC 8 clickable hyperlink for terminals that support it. */
export declare function osc8Link(url: string, label?: string): string;
/**
 * Make the links in a terminal answer CLICKABLE, and never lose the URL.
 *
 * The omnibox prints raw model text. A model asked for 'plain terminal text,
 * no markdown' still emits markdown links about half the time, so the reader
 * saw a literal `[CNN](https://www.cnn.com/)` -- and on the other half it
 * dropped the URL entirely and listed bare source NAMES, which is a citation
 * you cannot follow. Both were reported the same way: 'weak as hell and
 * doesn't even give clickable links'.
 *
 * So: markdown links become OSC 8 hyperlinks on their label, and any bare URL
 * left in the prose becomes one on itself. A terminal without OSC 8 support
 * ignores the escape and still shows the label -- which is why the markdown
 * form is REWRITTEN rather than merely detected: the fallback has to remain
 * readable, and `[CNN](url)` is not.
 *
 * Deliberately conservative: no styling, no reflow, no bullet rewriting. This
 * runs over the answer of every omnibox line, and a transform that guesses at
 * structure would mangle the shell one-liners the same feature exists to print.
 */
export declare function linkifyTerminal(text: string): string;
/** One row of a web-search tool result. */
export interface SearchHit {
    title: string;
    url: string;
    snippet: string;
}
/**
 * Recover the SOURCES out of a search tool's text output.
 *
 * WHY THE SHELL PARSES THIS INSTEAD OF TRUSTING THE ANSWER. Measured
 * 2026-08-23 against the live AitherSearch lane: the tool returned five dated
 * stories with full URLs and real snippets, and the 4B orchestrator answered
 * with a numbered list of OUTLET NAMES and generic blurbs -- 'CNN - Breaking
 * news, latest updates' -- naming outlets that were not in the tool result at
 * all. The retrieval was good and the synthesis threw it away, which is
 * indistinguishable to the reader from a bad search.
 *
 * So the sources are printed from the TOOL OUTPUT, not from the prose. Same
 * reasoning as answerFromSituation(): a fact the shell already holds must not
 * depend on a small model's mood.
 *
 * Format-agnostic on purpose -- awfind emits title/url/snippet triples and the
 * DuckDuckGo fallback emits its own shape, and pinning either spelling makes
 * this silently return nothing the day the other one is in use. A URL line is
 * the anchor; the nearest non-URL line above it is the title, below it the
 * snippet.
 */
export declare function parseSearchHits(output: string, limit?: number): SearchHit[];
/** Render recovered sources as a compact, clickable block. */
export declare function renderSources(hits: SearchHit[]): string;
export declare function humanizeTraceLabel(label: string): string;
export declare function renderBanner(info: {
    genesis: string;
    genesisOnline?: boolean;
    services?: number;
    agents?: number;
    llm?: string;
    user?: string;
    /** Active Aitherium workspace label (workspace-context.ts). */
    workspace?: string | null;
    serviceLines?: {
        name: string;
        up: boolean;
    }[];
    backendType?: string;
    backendName?: string;
    /** The ONE next action, already computed (`computeNextAction().line`). The inline
     *  boot prints it under the status line: "Connected · 1 service · 10 down" used to
     *  be the whole screen, and the owner's next move was left to working memory. */
    nextLine?: string;
    columns?: number;
}): void;
/**
 * Resolve `/api/files?path=...` image references to real file paths
 * and render as clickable OSC 8 terminal hyperlinks.
 */
export declare function resolveImagePath(relativePath: string): string;
/** Strip OSC-8 hyperlink escapes (blessed/TUI can't render them → raw `]8;;`). */
export declare function stripOsc8(text: string): string;
/** Open a local image in the OS default viewer (detached). Best-effort. */
export declare function openLocalImage(p: string): void;
/** Scan answer text for generated-image markdown and open any LOCAL ones in the
 *  OS viewer (so the user actually SEES the image — the TUI can't render it
 *  inline). Opt out with AITHER_AUTO_OPEN_IMAGES=0. */
export declare function autoOpenImagesFromText(text: string): void;
/**
 * Make model markdown safe for the terminal highlighter.
 *
 * Two failure modes seen live 2026-09-12 in a remote-shell answer:
 *   1. A fence whose info-string is PROSE - the model wrote "```powershell"
 *      then, without closing it, a line "A few practical notes:". marked took
 *      that line as the block's language and handed it to highlight.js, which
 *      logged `Could not find the language 'A few practical notes:'` and
 *      rendered the block wrong.
 *   2. An UNCLOSED fence - everything after the opening ``` gets swallowed into
 *      one code block and reflowed as code.
 *
 * Fix: keep a fence's language only when highlight.js knows it (first token,
 * `supportsLanguage`), else drop to plaintext, and close a dangling fence at
 * end-of-text. Well-formed markdown passes through untouched.
 *
 * This and `stripWrappingFence` below are complementary, not duplicates: this
 * one repairs a fence that sits ANYWHERE in the reply, and `stripWrappingFence`
 * handles the case where the entire reply IS one fence and skips parsing it at
 * all. Ported from the public mirror, where it was fixed first and existed only
 * there -- the sync lane mirrors this tree destructively, so a fix living only
 * on the mirror is a fix the next sync deletes.
 */
export declare function sanitizeCodeFences(md: string): string;
export declare function renderMarkdown(text: string): string;
export interface StreamRenderer {
    onEvent(event: SSEEvent): void;
    /** Start the spinner BEFORE the first SSE event arrives.
     *
     *  Every startSpinner() call site lives inside onEvent(), and the earliest
     *  fires on `session_start` -- so the window between the user pressing Enter
     *  and the first byte off the wire had NO indication of any kind. Measured
     *  2026-09-02: a cloud-routed turn ran 133.4s and the user reported it as a
     *  hang. Local is 0.24s, but time-to-first-byte is a property of whichever
     *  backend answered, so it is unbounded and must not be left uncovered. */
    begin(text?: string): void;
    getContent(): string;
    /** End-of-turn cleanup. `aborted` = the user interrupted (Ctrl+C) — skip
     *  the "stream ended before completion" warning in that case. */
    finish(aborted?: boolean): void;
    /** Full trace of all events received during this session prompt. */
    getTrace(): SSEEvent[];
    /** Session profile for persistence and future reference. */
    getSessionProfile(): SessionProfile;
    /** Get the timeline instance (new-trace only, null otherwise). */
    getTimeline?(): any;
    /** Buffered rich telemetry for the trace overlays (new-trace only). */
    getThoughts?(): any[];
    getNeuronState?(): any;
    getFlameData?(): any;
    getKnowledgeGraph?(): any;
    /** Re-render the trace pane between turns (idle avatar breathing / speaking mouth). */
    renderIdleFrame?(status?: 'idle' | 'thinking' | 'talking' | 'done' | 'error'): void;
}
export interface SessionProfile {
    session_id: string;
    prompt: string;
    started_at: string;
    duration_ms: number;
    event_count: number;
    model: string;
    agent: string;
    events: SSEEvent[];
    tool_calls: Array<{
        name: string;
        args: any;
        timestamp: number;
    }>;
    thinking_traces: string[];
    context_sources: Record<string, any>;
    errors: string[];
}
export interface SessionArtifact {
    filename: string;
    path: string;
    size: number;
    language: string;
    retrieve_cmd: string;
    download_url: string;
    timestamp: string;
}
export declare function getSessionArtifacts(): SessionArtifact[];
export declare function clearSessionArtifacts(): void;
/** Register a locally-saved file as a session artifact (so /get + /artifacts find it). */
export declare function addSessionArtifact(a: {
    path: string;
    size?: number;
    language?: string;
}): number;
export declare function createStreamRenderer(sessionId?: string, prompt?: string, steeringBar?: SteeringBar): StreamRenderer;
export declare function formatTable(headers: string[], rows: string[][]): string;
/**
 * Keeps a fixed input bar at the bottom of the terminal while
 * stream output scrolls above.  Uses DECSTBM (Set Scrolling Region)
 * to physically separate the output area from the bar — no stdout
 * monkey-patching, no erase/redraw races.
 *
 * Layout:
 *   Rows 1 to (rows-3):  SCROLL REGION — all output, tokens, spinners
 *   Row (rows-2):         Status spinner (e.g., "generation...")
 *   Row (rows-1):         Separator line ────────
 *   Row (rows):           [steer] > input
 *
 * Output cannot collide with the bar because they occupy different
 * terminal regions.
 */
export declare class SteeringBar {
    private _active;
    private _inputText;
    private _statusText;
    private _spinFrame;
    private _spinTimer;
    private _tokenMode;
    private _resizeHandler;
    private _resizeTimer;
    private _lastRows;
    private static readonly _SPIN_CHARS;
    get active(): boolean;
    get inputText(): string;
    activate(): void;
    /** Debounced, artifact-free resize repaint. */
    private _handleResize;
    deactivate(): void;
    /** Set scroll region and draw bar, preserving cursor position. */
    private _setupRegion;
    /** Show spinner + status text in the bar (replaces ora when bar is active). */
    setStatus(text: string): void;
    /** Clear status text. */
    clearStatus(): void;
    /** Update displayed input text (called from readline _ttyWrite hook). */
    setInput(text: string): void;
    /** Clear input after steer send. */
    clearInput(): void;
    enterTokenMode(): void;
    exitTokenMode(): void;
    /**
     * Draw the fixed bottom bar — single atomic write.
     * Uses absolute positioning outside the scroll region, then restores
     * cursor back into the scroll region.
     */
    private _drawBar;
}
