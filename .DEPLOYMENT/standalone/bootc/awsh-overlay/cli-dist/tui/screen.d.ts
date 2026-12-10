import './wide-chars.js';
import { type GraphicsProtocol } from './terminal-graphics.js';
/** The trace pane is declared `left: '60%'`; the layout maths must agree with that. */
export declare const TRACE_LEFT_FRACTION = 0.6;
/** Minimum columns the trace pane keeps when an avatar is docked beside it. */
export declare const MIN_TRACE_COLS = 28;
/** Minimum columns the output pane keeps when trace is hidden and an avatar is docked. */
export declare const MIN_OUTPUT_COLS = 52;
/** 1-based terminal row where the docked avatar starts (row 1 is the top statusBar). */
export declare const AVATAR_TOP_ROW = 2;
export interface AvatarLayout {
    /** Columns the avatar may occupy (clamped). */
    avatarCols: number;
    /** Value for the rightmost pane's `right` offset, so it stops before the avatar. */
    traceRight: number;
    /** 1-based terminal column the avatar starts painting at (matches paintAvatar). */
    avatarStartCol: number;
    /** Columns the trace pane is left with. */
    traceCols: number;
}
/**
 * Avatar layout when the trace pane is hidden (boot state): output owns the screen
 * and yields `traceRight` columns on its right edge so the docked avatar NEVER
 * overpaints chat text or the top status bar. Pure.
 */
export declare function avatarLayoutWhenTraceHidden(screenCols: number, requestedAvatarCols: number, minOutputCols?: number): AvatarLayout;
/**
 * Where the docked avatar goes, and how much the trace pane must give up for it.
 *
 * Pure so the non-overlap invariant is testable — it is not otherwise, because the avatar is
 * painted RAW at absolute terminal coordinates (blessed downsamples 24-bit truecolor, which
 * is why this pane bypasses it) and blessed therefore cannot lay out around it. Before this
 * existed, the avatar was painted at `cols - w - 1` down the full pane height with no
 * reservation at all, i.e. directly on top of the trace pane: half-blocks and trace text
 * ended up interleaved in the same rows, which read as a corrupted terminal.
 */
export declare function avatarLayout(screenCols: number, requestedAvatarCols: number, minTraceCols?: number): AvatarLayout;
export interface PickerItem {
    label: string;
    value: string;
    description?: string;
    separator?: boolean;
}
export interface TuiSurface {
    screen: any;
    input: any;
    /** Append raw streamed text (may contain partial lines / ANSI) to OUTPUT. */
    appendOutput(text: string): void;
    /** Append a finished line to OUTPUT (adds its own newline). */
    outputLine(line: string): void;
    /** Current OUTPUT length — a checkpoint for replaceOutputFrom (markdown render). */
    markCheckpoint(): number;
    /** Replace OUTPUT content from a checkpoint onward (used to swap streamed text for rendered markdown). */
    replaceOutputFrom(offset: number, text: string): void;
    /** Prepend text to the TOP of OUTPUT, keeping the viewport anchored (relay scrollback). */
    prependOutput(text: string): void;
    /** Append one line to the TRACE pane (into the current turn thread). */
    traceLine(line: string): void;
    /** Start a new collapsible trace thread for a user turn (collapses prior ones). */
    startTraceTurn(label: string): void;
    /** Mark the current trace thread done/error and stamp its duration in the header. */
    finishTraceTurn(status: 'done' | 'error'): void;
    /** Set the one-line STATUS strip (transient messages: working…, aborted, toggles). */
    setStatus(text: string): void;
    /** Set the PERSISTENT top status bar from pre-styled clickable segments. Each
     *  segment's `key` is handed back to onStatusAction when the user clicks it. */
    setStatusBar(segments: {
        key: string;
        text: string;
        plain: string;
    }[]): void;
    /** Relay mode: set the trace pane's label + raw content (the participant roster). */
    setTracePanel(label: string, lines: string[]): void;
    /** Current trace pane inner width (for live timeline renders); optional. */
    getTraceWidth?(): number;
    /** Current OUTPUT pane inner text width — the width the answer must reflow to
     *  so blessed's own wrap:true never RE-wraps it into ragged orphan lines. */
    getOutputWidth?(): number;
    /** Sync the row→node map from a live timeline render (click handling); optional. */
    setTraceRowToNodeMap?(map: Map<number, any>): void;
    /** Set the output pane's label (e.g. the active relay channel). */
    setOutputLabel(label: string): void;
    /** Clear both content panes. */
    clearPanes(): void;
    /** Show/hide the TRACE pane (OUTPUT widens to fill). */
    toggleTrace(): void;
    isTraceVisible?(): boolean;
    /** Stash the suggested follow-ups from the last turn so a bare digit in the
     *  input box can expand to "send the Nth follow-up". Cleared when consumed. */
    setPendingFollowups(items: string[]): void;
    /** The currently-stashed follow-ups (empty if none / already consumed). */
    getPendingFollowups(): string[];
    /** Coalesced repaint. */
    render(): void;
    /** Focus the input box for typing. */
    focusInput(): void;
    /** Tear down the screen and restore the terminal. */
    destroy(): void;
    /** Whether the command picker overlay is open (suppresses chat input). */
    pickerOpen(): boolean;
    /** Show a filterable command picker; resolves with the chosen value or null. */
    showPicker(title: string, items: PickerItem[], initialFilter?: string): Promise<string | null>;
    /** Show a full-screen scrollable document viewer over pre-rendered lines
     *  (markdown/code/text). Resolves when the user closes it (q/Esc). */
    showViewer(title: string, lines: string[], opts?: ViewerOptions): Promise<void>;
    /** Update the content of an open viewer (live polling). No-op if viewer not open. */
    updateViewer?(lines: string[]): void;
    /** Show a full-screen multi-line text editor seeded with `initialText`.
     *  `onSave(text)` persists and returns an error string (or null on success).
     *  Resolves when the user closes the editor (Esc/Ctrl+Q). */
    showEditor(title: string, initialText: string, onSave: (text: string) => Promise<string | null>): Promise<void>;
    /**
     * Suspend the blessed screen, run `fn` on the REAL terminal (so command
     * handlers' console.log / ora spinners / @inquirer prompts all work and don't
     * corrupt the TUI), wait for a keypress, then restore the TUI. This is how
     * `/commands` (including interactive ones like /login) run inside the TUI.
     */
    runDetached(label: string, fn: () => Promise<void> | void): Promise<void>;
    /** Set the timeline instance (new-trace only). Called after renderer is created. */
    setTimeline(timeline: any): void;
    /** Animate portrait frames on the RAW terminal (bypasses blessed, which
     *  downsamples 24-bit truecolor to its 16/256 palette). Any key closes. */
    showPortraitFrames(frames: string[][], intervalMs?: number): Promise<void>;
    /** Toggle a PERSISTENT avatar pane painted in the top-right corner (starting below the
     *  top status bar, never overlapping output or trace). Supports native Kitty/Sixel/iTerm2
     *  pixel graphics alongside 24-bit half-block fallback, plus a live caption line. */
    setAvatarPane(frames: string[][] | null, opts?: {
        isSpeaking?: () => boolean;
        talkFrames?: string[][];
        nativeFrames?: (string | null)[];
        talkNativeFrames?: (string | null)[];
        protocol?: GraphicsProtocol;
        imageId?: number;
        caption?: () => string;
    }): boolean;
    /** Widest avatar (in columns) that can be docked without squeezing the trace pane
     *  below a readable width. Render frames at MOST this wide — the avatar is painted raw
     *  over the terminal, so anything wider silently overwrites trace content. */
    maxAvatarCols(): number;
}
/** Optional input line on a viewer (the sessions cockpit's steer line). */
export interface ViewerOptions {
    /** Called with the typed line on Enter; resolves with a one-line status to show. */
    onSubmit?: (text: string) => Promise<string>;
    /** Hint shown in the label, e.g. the row's capability tier. */
    inputHint?: string;
}
export interface TuiScreenOpts {
    title?: string;
    onSubmit: (line: string) => void;
    onInterrupt: () => void;
    onHistory?: (dir: 'up' | 'down') => string | null;
    /** Tab pressed: given the current input, return a replacement value or null. */
    onTab?: (value: string) => string | null;
    /** Slash pressed on an empty input line → open the command picker. */
    onSlash?: () => void;
    /** Fired on each printable keystroke (debounce + use for relay typing). */
    onType?: () => void;
    /** Fired when the OUTPUT pane is scrolled to the top (relay scrollback). */
    onScrollTop?: () => void;
    /** Open a live overlay (Ctrl+F flame · Ctrl+N neurons · Ctrl+R reasoning · Ctrl+A affect · Ctrl+P portrait · Ctrl+K graph · Ctrl+S sessions · Ctrl+O storage). */
    onOverlay?: (kind: 'flame' | 'neurons' | 'reasoning' | 'affect' | 'portrait' | 'graph' | 'sessions' | 'room' | 'storage') => void;
    /** A segment of the persistent status bar was clicked (its `key`). */
    onStatusAction?: (key: string) => void;
    /** Timeline instance for new trace rendering (when AITHER_NEW_TRACE=1). */
    timeline?: any;
}
export declare function createTuiScreen(opts: TuiScreenOpts): TuiSurface;
