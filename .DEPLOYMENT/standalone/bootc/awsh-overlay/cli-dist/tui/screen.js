/**
 * neo-blessed 3-pane surface for AitherShell.
 *
 *   ┌─ output (100% until there IS trace) ────┐
 *   │ answer streams here                     │
 *   ├─────────────────────────────────────────┤
 *   │ status line                             │
 *   ├─────────────────────────────────────────┤
 *   │ message > ▌                             │
 *   └─────────────────────────────────────────┘
 *
 * …then the split appears on the first trace line:
 *
 *   ┌─ output (≈60%) ───────┬─ trace (≈40%) ─┐
 *   │ answer streams here    │ live pipeline  │
 *   │ (independently scroll) │ telemetry      │
 *   └────────────────────────┴────────────────┘
 *
 * The trace pane starts HIDDEN: reserving 40% of a wide terminal for an EMPTY
 * pane left a huge dead zone at boot. It auto-reveals when there is real trace
 * content (revealTrace), and an explicit Ctrl+T always wins after that.
 *
 * OUTPUT and TRACE each own a real scroll buffer (mouse wheel + PageUp/Down),
 * so long output is never "eaten" — the bug the old DECSTBM SteeringBar caused.
 */
import { createRequire } from 'node:module';
import chalk from 'chalk';
// Side-effecting: corrects neo-blessed's emoji cell widths BEFORE any screen is
// built. Without it, one emoji in an answer scrambles the rest of that line
// See wide-chars.ts for the measurement and why a headless repro
// cannot see it.
import './wide-chars.js';
import { fitSegments, fitText } from './status-bar-fit.js';
import { clearKittyImage } from './terminal-graphics.js';
const nodeRequire = createRequire(import.meta.url);
const blessed = nodeRequire('neo-blessed');
/** The trace pane is declared `left: '60%'`; the layout maths must agree with that. */
export const TRACE_LEFT_FRACTION = 0.6;
/** Minimum columns the trace pane keeps when an avatar is docked beside it. */
export const MIN_TRACE_COLS = 28;
/** Minimum columns the output pane keeps when trace is hidden and an avatar is docked. */
export const MIN_OUTPUT_COLS = 52;
/** 1-based terminal row where the docked avatar starts (row 1 is the top statusBar). */
export const AVATAR_TOP_ROW = 2;
/**
 * Avatar layout when the trace pane is hidden (boot state): output owns the screen
 * and yields `traceRight` columns on its right edge so the docked avatar NEVER
 * overpaints chat text or the top status bar. Pure.
 */
export function avatarLayoutWhenTraceHidden(screenCols, requestedAvatarCols, minOutputCols = MIN_OUTPUT_COLS) {
    const cols = Math.max(1, Math.floor(screenCols) || 1);
    const room = Math.max(0, cols - minOutputCols - 1);
    const maxAllowed = Math.min(room, Math.floor(cols * 0.32));
    const avatarCols = Math.max(0, Math.min(Math.floor(requestedAvatarCols), maxAllowed));
    if (avatarCols <= 0) {
        return { avatarCols: 0, traceRight: 0, avatarStartCol: cols, traceCols: cols };
    }
    const traceRight = avatarCols + 1;
    return {
        avatarCols,
        traceRight,
        avatarStartCol: Math.max(1, cols - avatarCols),
        traceCols: cols - traceRight,
    };
}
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
export function avatarLayout(screenCols, requestedAvatarCols, minTraceCols = MIN_TRACE_COLS) {
    const cols = Math.max(1, Math.floor(screenCols) || 1);
    const traceLeft = Math.floor(cols * TRACE_LEFT_FRACTION);
    const region = Math.max(0, cols - traceLeft);
    // Leave the trace its minimum, plus 1 column of gutter between the two.
    const room = region - minTraceCols - 1;
    const avatarCols = Math.max(0, Math.min(Math.floor(requestedAvatarCols), room));
    if (avatarCols <= 0) {
        // Too narrow to show both — no avatar, trace keeps everything.
        return { avatarCols: 0, traceRight: 0, avatarStartCol: cols, traceCols: region };
    }
    const traceRight = avatarCols + 1;
    return {
        avatarCols,
        traceRight,
        avatarStartCol: Math.max(1, cols - avatarCols),
        traceCols: region - traceRight,
    };
}
export function createTuiScreen(opts) {
    // Load new-trace dependencies (flag-gated)
    let COLORS_imported = null;
    let showToolResultViewerFn = null;
    const useNewTrace = process.env.AITHER_NEW_TRACE !== '0';
    if (useNewTrace) {
        try {
            const themeModule = nodeRequire('./theme.js');
            COLORS_imported = themeModule.COLORS;
            const toolViewerModule = nodeRequire('./tool-result-viewer.js');
            showToolResultViewerFn = toolViewerModule.showToolResultViewer;
        }
        catch (e) {
            // Silently fall back if imports fail
            process.env.AITHER_TRACE_VERBOSE && console.error('Failed to load new-trace modules:', e);
        }
    }
    // Force SGR (1006) mouse reporting BEFORE the screen (and its lazy
    // program.enableMouse()) initialises. neo-blessed picks the mouse mode purely
    // from $TERM: for xterm-256color it enables vt200Mouse + utfMouse (1005) but
    // NOT SGR. Windows Terminal doesn't implement UTF-8 mouse (1005), so the raw
    // high bytes get UTF-8-decoded and the X10 coordinate parse corrupts/drops the
    // event — which is why mouse-wheel scroll and click-to-toggle-thread did
    // nothing. SGR is pure ASCII (no encoding ambiguity), universally supported,
    // and the input parser already decodes it. BLESSED_FORCE_MODES is blessed's
    // own escape hatch and is read at enableMouse() time. vt200Mouse(1000) reports
    // button press/release + wheel — all we need; we skip cell/all-motion to avoid
    // a mousemove event storm.
    if (!process.env.BLESSED_FORCE_MODES) {
        process.env.BLESSED_FORCE_MODES = 'SGRMOUSE=1,VT200MOUSE=1';
    }
    const screen = blessed.screen({
        smartCSR: true, fullUnicode: true, mouse: true,
        title: opts.title || 'AitherShell', autoPadding: true, warnings: false,
    });
    // Belt-and-suspenders: guarantee mouse reporting is on even if no element's
    // newListener happened to trigger it first. Idempotent; re-reads the env modes.
    try {
        screen.program.enableMouse();
    }
    catch { /* terminal may not support it */ }
    const paneBottom = 4;
    // Blessed-safe 256-color / named Obsidian palette (hex strings render invisible on WT)
    const traceBorderColor = 'grey';
    const inputBorderColor = 'grey';
    // Minimal Obsidian header strip across the top row. Click a segment → onStatusAction(key).
    const statusBar = blessed.box({
        parent: screen, top: 0, left: 0, right: 0, height: 1, tags: false, mouse: true,
        style: { bg: 235, fg: 250 },
    });
    // Borderless full-width conversation pane (Claude Code / Codex feel) with clean breathing room.
    const output = blessed.box({
        parent: screen, top: 1, left: 0, width: '100%', bottom: paneBottom,
        tags: false, padding: { left: 2, right: 2 },
        scrollable: true, alwaysScroll: true, keys: true, mouse: true,
        scrollbar: { ch: ' ', inverse: true }, wrap: false, // don't re-wrap already-formatted lines
        style: { fg: 'white' },
    });
    const traceTurns = [];
    // Rendered-line-index → turn-index, for click-to-toggle on header rows.
    let traceHeaderRows = new Map();
    let userPinnedTrace = false;
    // New-trace: store rowToNodeMap from timeline renders
    let traceRowToNodeMap = new Map();
    let lastToolDetail = null; // Cache for 'e' key binding
    const trace = blessed.box({
        parent: screen, top: 1, left: '60%', right: 0, bottom: paneBottom,
        label: ' trace ', border: 'line', tags: false,
        scrollable: true, alwaysScroll: true, wrap: false, // trace lines are pre-formatted
        keys: true, mouse: true, scrollbar: { ch: ' ', inverse: true },
        style: { border: { fg: traceBorderColor }, label: { fg: traceBorderColor } },
    });
    const status = blessed.box({
        parent: screen, bottom: 3, left: 0, right: 0, height: 1, tags: false,
        style: { fg: 248, bg: 235 },
    });
    // Display-only box — input is driven manually (see onKey below), NOT via
    // blessed's readInput, which double-delivers keys to the element on this terminal.
    const input = blessed.box({
        parent: screen, bottom: 0, left: 0, right: 0, height: 3,
        border: { type: 'line' }, tags: false, padding: 0,
        style: {
            border: { fg: inputBorderColor },
            label: { fg: 'grey' },
            focus: { border: { fg: 'cyan' }, label: { fg: 'cyan' } },
        },
    });
    // ── OUTPUT streaming buffer + scroll pinning ───────────────────
    let outputBuf = '';
    let userPinnedOutput = false;
    let dirty = false;
    let renderTimer = null;
    function atBottom(el) {
        try {
            return el.getScrollPerc() >= 99;
        }
        catch {
            return true;
        }
    }
    function atTop(el) {
        try {
            return el.getScrollPerc() <= 1;
        }
        catch {
            return false;
        }
    }
    function flush() {
        renderTimer = null;
        // NOTE: flush() runs in a setTimeout (timer) context — it is NOT inside the
        // stream for-await try/catch. A throw from any blessed call here would escape
        // as an uncaughtException → the global crash reporter calls process.exit(1) →
        // the whole TUI dies mid-turn (observed: long grounded follow-up renders
        // intermittently throw under fullUnicode). Swallow render faults so a single
        // bad repaint never tears the session down; the next scheduleRender recovers.
        try {
            if (dirty) {
                // Preserve the user's scroll position across streamed appends: setContent
                // resets the view, so when the user has scrolled up (pinned) we restore
                // their top line instead of yanking them to the bottom on every token.
                const base = output.childBase || 0;
                output.setContent(outputBuf);
                if (!userPinnedOutput)
                    output.setScrollPerc(100);
                else {
                    try {
                        output.scrollTo(base);
                    }
                    catch { /* */ }
                }
                dirty = false;
            }
            screen.render();
        }
        catch { /* transient blessed repaint fault — recovered on next render */ }
    }
    function scheduleRender() { if (!renderTimer)
        renderTimer = setTimeout(flush, 1000 / 30); }
    function appendOutput(text) {
        if (!text)
            return;
        outputBuf += text;
        dirty = true;
        scheduleRender();
    }
    function outputLine(line) {
        appendOutput((outputBuf && !outputBuf.endsWith('\n') ? '\n' : '') + line + '\n');
    }
    /** Prepend text to the TOP of the output (relay scrollback). Keeps the viewport
     *  anchored by shifting scroll down by the number of added lines, so older
     *  history loading-in doesn't make the visible content jump. */
    function prependOutput(text) {
        if (!text)
            return;
        const t = text.endsWith('\n') ? text : text + '\n';
        const addedLines = (t.match(/\n/g) || []).length;
        outputBuf = t + outputBuf;
        dirty = true;
        try {
            output.setContent(outputBuf);
            output.scrollTo((output.childBase || 0) + addedLines);
            userPinnedOutput = !atBottom(output);
        }
        catch { /* */ }
        scheduleRender();
    }
    function markCheckpoint() { return outputBuf.length; }
    let pendingFollowups = [];
    function setPendingFollowups(items) { pendingFollowups = Array.isArray(items) ? items.slice(0, 9) : []; }
    function getPendingFollowups() { return pendingFollowups; }
    function replaceOutputFrom(offset, text) {
        if (offset < 0 || offset > outputBuf.length)
            return;
        outputBuf = outputBuf.slice(0, offset) + text;
        dirty = true;
        clearRegion(output); // markdown render may be shorter than the streamed text — blank stale tail
        scheduleRender();
    }
    function _turnHeader(t) {
        const arrow = t.collapsed ? '▸' : '▾';
        const icon = t.status === 'done' ? chalk.green('✓')
            : t.status === 'error' ? chalk.red('✗') : chalk.yellow('⚡');
        const dur = t.durationMs != null ? chalk.dim(`  ${(t.durationMs / 1000).toFixed(1)}s`)
            : t.collapsed && t.lines.length ? chalk.dim(`  (${t.lines.length})`) : '';
        return `${chalk.cyan(arrow)} ${icon} ${chalk.cyan(t.label)}${dur}`;
    }
    // Blank a pane's inner content rectangle in the screen buffer before a repaint.
    // Under fullUnicode, blessed's box render miscounts wide chars (emoji) in
    // wrapped lines and skips some cells, so when content SHRINKS (a turn collapses,
    // markdown replaces a longer stream) the old glyphs are left behind as
    // "character bleed". clearRegion writes spaces + marks those cells dirty so the
    // next render redraws them clean. Cheap (buffer-only, no terminal clear → no
    // flicker); the box border is preserved by insetting 1 cell. lpos exists only
    // after the first render — the very first paint can't ghost, so skipping is safe.
    function clearRegion(el) {
        const p = el.lpos;
        if (!p)
            return;
        try {
            screen.clearRegion(p.xi + 1, p.xl - 1, p.yi + 1, p.yl - 1);
        }
        catch { /* */ }
    }
    function renderTrace() {
        // Under new-trace, the 120ms timeline ticker (setTracePanel) is the SOLE
        // owner of the trace box. The legacy per-turn `traceTurns` view must not
        // paint here or it stomps the timeline every time something calls traceLine/
        // startTraceTurn (job updates, pre-flight warnings, retries) — that collision
        // is what produced the garbled "⚡ … → 0 tok" legacy rows over the timeline.
        if (useNewTrace)
            return;
        clearRegion(trace);
        const out = [];
        traceHeaderRows = new Map();
        traceTurns.forEach((t, ti) => {
            traceHeaderRows.set(out.length, ti);
            out.push(_turnHeader(t));
            if (!t.collapsed)
                for (const l of t.lines)
                    out.push(l);
        });
        // Belt-and-suspenders against blessed "character bleed": when the trace
        // SHRINKS (a long turn collapses into a short new one) blessed's wide-char
        // (emoji) miscount in wrapped lines leaves stale glyphs in the now-uncovered
        // rows. clearRegion alone proved unreliable for this, so when the content is
        // shorter than the pane, pad with blank lines so setContent paints over every
        // visible row. Skip when the user has scrolled up (don't perturb their view)
        // or when content already fills/overflows the pane (no uncovered rows).
        if (!userPinnedTrace) {
            const innerH = (typeof trace.height === 'number' ? trace.height : 0) - 2;
            while (innerH > out.length)
                out.push('');
        }
        const base = trace.childBase || 0;
        try {
            trace.setContent(out.join('\n'));
            if (!userPinnedTrace)
                trace.setScrollPerc(100);
            else {
                try {
                    trace.scrollTo(base);
                }
                catch { /* */ }
            }
        }
        catch { /* transient blessed fault — recovered on next render */ }
        scheduleRender();
    }
    /** Begin a new trace thread; collapse prior threads into the running history. */
    function startTraceTurn(label) {
        revealTrace(); // there is now trace content worth the split
        for (const t of traceTurns)
            t.collapsed = true;
        traceTurns.push({ label, lines: [], collapsed: false, status: 'running', startedAt: Date.now() });
        renderTrace();
    }
    /** Mark the current thread done/error + stamp its duration (shown in header). */
    function finishTraceTurn(status) {
        const t = traceTurns[traceTurns.length - 1];
        if (!t || t.status !== 'running')
            return;
        t.status = status;
        t.durationMs = Date.now() - t.startedAt;
        renderTrace();
    }
    function traceLine(line) {
        revealTrace(); // there is now trace content worth the split
        if (!traceTurns.length)
            traceTurns.push({ label: 'session', lines: [], collapsed: false, status: 'running', startedAt: Date.now() });
        traceTurns[traceTurns.length - 1].lines.push(line);
        renderTrace();
    }
    /** Toggle collapse on the turn whose header is at rendered content row `row`. */
    function toggleTurnAtRow(row) {
        const ti = traceHeaderRows.get(row);
        if (ti == null)
            return;
        traceTurns[ti].collapsed = !traceTurns[ti].collapsed;
        renderTrace();
    }
    /** Collapse-all ⇄ expand-all (Ctrl+E). */
    function toggleAllTurns() {
        const anyOpen = traceTurns.some(t => !t.collapsed);
        for (const t of traceTurns)
            t.collapsed = anyOpen;
        renderTrace();
    }
    // Click a turn header to expand/collapse it.
    // With new-trace: also check for tool clicks and open viewer.
    trace.on('click', (data) => {
        try {
            const row = (data.y - trace.atop - trace.itop) + (trace.childBase || 0);
            if (useNewTrace && traceRowToNodeMap.has(row)) {
                const node = traceRowToNodeMap.get(row);
                if (node?.type === 'tool' && node?.data && showToolResultViewerFn) {
                    lastToolDetail = node.data;
                    void showToolResultViewerFn(screen, node.data);
                    return;
                }
            }
            toggleTurnAtRow(row);
        }
        catch { /* */ }
    });
    // Fit the row instead of overflowing it: a one-line HUD that wraps costs two rows
    // and the second one is a ragged fragment (see status-bar-fit.ts).
    function setStatus(text) {
        const columns = process.stdout.columns || 80;
        status.setContent('  ' + fitText(text || '', Math.max(8, columns - 2)));
        scheduleRender();
    }
    // ── Persistent clickable status bar ───────────────────────────
    // Segments are laid out left→right separated by " │ "; we record each segment's
    // [start,end) column range so a click maps back to its action key.
    let barRanges = [];
    const BAR_SEP = chalk.dim(' │ ');
    const BAR_SEP_W = 3;
    function setStatusBar(segments) {
        try {
            barRanges = [];
            // Keep what FITS and count the rest. The brand (segment 0) is never dropped:
            // its fixed position is how the row is recognised at a glance.
            const columns = process.stdout.columns || 80;
            // Reserve the leading space: fitSegments budgets the JOINED width, and the row
            // is printed as `' ' + segments`. Without the -1 a row that exactly fills the
            // terminal wraps one cell onto the next line.
            const { kept, hidden } = fitSegments(segments, Math.max(1, columns - 1), BAR_SEP);
            const shown = kept.slice();
            let used = 1; // the leading space
            for (let i = 0; i < shown.length; i++)
                used += (i ? BAR_SEP_W : 0) + shown[i].plain.length;
            if (hidden > 0) {
                const plain = '+' + hidden;
                // Only when the count itself fits — a clipped "+1" is worse than none.
                if (used + BAR_SEP_W + plain.length <= columns) {
                    shown.push({ key: 'more', text: chalk.dim(plain), plain });
                }
            }
            let content = ' ';
            let col = 1; // leading space
            shown.forEach((s, i) => {
                if (i) {
                    content += BAR_SEP;
                    col += BAR_SEP_W;
                }
                const start = col;
                content += s.text;
                col += s.plain.length;
                barRanges.push({ start, end: col, key: s.key });
            });
            statusBar.setContent(content);
            scheduleRender();
        }
        catch { /* the bar must never break the TUI */ }
    }
    statusBar.on('click', (data) => {
        try {
            const x = (data.x ?? 0) - (statusBar.aleft ?? 0);
            const hit = barRanges.find(r => x >= r.start && x < r.end);
            // Hand off to the action and DO NOT refocus here: actions that open a viewer
            // (showViewer) call box.focus() themselves — stealing focus back to the input
            // would break their Esc/q key bindings (the viewer only gets keys while focused).
            if (hit && opts.onStatusAction)
                opts.onStatusAction(hit.key);
        }
        catch { /* */ }
    });
    function setTracePanel(label, lines) {
        revealTrace(); // relay roster etc — real content, show the pane
        clearRegion(trace);
        try {
            trace.setLabel(` ${label} `);
        }
        catch { /* */ }
        const base = trace.childBase || 0;
        trace.setContent(lines.join('\n'));
        if (!userPinnedTrace)
            trace.setScrollPerc(100);
        else {
            try {
                trace.scrollTo(base);
            }
            catch { /* */ }
        }
        scheduleRender();
    }
    function setOutputLabel(label) {
        try {
            output.setLabel(` ${label} `);
        }
        catch { /* */ }
        scheduleRender();
    }
    function getTraceWidth() {
        try {
            return Math.max(10, trace.width - 2);
        }
        catch {
            return 40;
        }
    }
    function getOutputWidth() {
        // Inner text width = box width − border(2) − scrollbar(1) − left margin(2).
        // The answer must reflow to THIS width so blessed never re-wraps pre-formatted lines.
        // ChatFormatter adds a 2-column left margin for visual breathing room.
        try {
            return Math.max(20, output.width - 5);
        }
        catch {
            return 66;
        }
    }
    function setTraceRowToNodeMap(map) {
        traceRowToNodeMap = map;
    }
    function clearPanes() {
        outputBuf = '';
        dirty = true;
        output.setContent('');
        traceTurns.length = 0;
        traceHeaderRows = new Map();
        trace.setContent('');
        scheduleRender();
    }
    // Start with the trace pane HIDDEN so OUTPUT owns the full width. At boot the
    // trace pane has nothing in it, and reserving 40% of the screen for an empty
    // box left a huge dead zone beside a mostly-empty output pane — the single
    // worst thing about the TUI on a wide terminal (owner screenshot 2026-07-24).
    // The split appears automatically on the first trace line (revealTrace) and the
    // user's own Ctrl+T choice always wins after that (userPinnedTrace).
    let traceVisible = false;
    let splitPct = 60; // OUTPUT pane width %; the rest is the trace pane.
    let reservedAvatarCols = null;
    trace.hide();
    output.width = '100%';
    function applySplit() {
        const screenCols = Number(screen.width) || process.stdout.columns || 100;
        if (traceVisible) {
            output.position.right = undefined;
            output.width = `${splitPct}%`;
            trace.left = `${splitPct}%`;
            trace.position.right = reservedAvatarCols == null
                ? 0
                : avatarLayout(screenCols, reservedAvatarCols).traceRight;
        }
        else {
            const right = reservedAvatarCols == null
                ? 0
                : avatarLayoutWhenTraceHidden(screenCols, reservedAvatarCols).traceRight;
            if (right > 0) {
                output.position.width = undefined;
                output.position.right = right;
            }
            else {
                output.position.right = undefined;
                output.width = '100%';
            }
        }
    }
    /** Reveal the split only when AWSH_AUTO_TRACE=1 is opted in; otherwise keep the
     *  sleek single-column Obsidian layout (Ctrl+T toggles the trace pane anytime). */
    function revealTrace() {
        if (process.env.AWSH_AUTO_TRACE !== '1')
            return;
        if (traceVisible || userPinnedTrace)
            return;
        traceVisible = true;
        trace.show();
        applySplit();
        scheduleRender();
    }
    function toggleTrace() {
        traceVisible = !traceVisible;
        userPinnedTrace = true; // an explicit choice — auto-reveal must not fight it
        if (traceVisible) {
            trace.show();
            applySplit();
        }
        else {
            trace.hide();
            applySplit();
        }
        screen.render();
    }
    // Mouse capture vs terminal text selection. While blessed owns the mouse (the
    // default — needed for wheel scroll + click-to-toggle-thread) the terminal's
    // own click-drag selection is intercepted, so you can't highlight to copy.
    // Ctrl+G releases the mouse back to the terminal (select/copy freely); Ctrl+G
    // again re-grabs it for scroll. (Tip: most terminals also do Shift+drag while
    // captured.)
    let mouseCaptured = true;
    function toggleMouse() {
        mouseCaptured = !mouseCaptured;
        try {
            if (mouseCaptured)
                screen.program.enableMouse();
            else
                screen.program.disableMouse();
        }
        catch { /* terminal may not support it */ }
        setStatus(mouseCaptured
            ? 'mouse: captured (wheel scroll on) — Ctrl+G to release for copy/paste'
            : 'mouse: released — drag to select/copy · Ctrl+G to re-enable scroll');
        screen.render();
    }
    /** Adjust the output/trace split (Ctrl+←/→). +delta widens output. */
    function resizeSplit(delta) {
        if (!traceVisible)
            return;
        splitPct = Math.max(30, Math.min(85, splitPct + delta));
        applySplit();
        screen.render();
    }
    function scrollOutput(amount) {
        try {
            output.scroll(amount);
            userPinnedOutput = !atBottom(output);
            screen.render();
        }
        catch { /* */ }
    }
    function scrollTrace(amount) {
        try {
            trace.scroll(amount);
            userPinnedTrace = !atBottom(trace);
            screen.render();
        }
        catch { /* */ }
    }
    output.on('scroll', () => {
        userPinnedOutput = !atBottom(output);
        if (atTop(output))
            opts.onScrollTop?.(); // relay scrollback (caller guards re-entrancy)
    });
    trace.on('scroll', () => { userPinnedTrace = !atBottom(trace); });
    // Mouse wheel scrolls whichever pane is under the cursor — independently, and
    // without needing focus. (blessed's built-in wheel scroll doesn't update our
    // pin state, so route through scrollOutput/scrollTrace which do.)
    output.on('wheelup', () => scrollOutput(-3));
    output.on('wheeldown', () => scrollOutput(3));
    trace.on('wheelup', () => scrollTrace(-3));
    trace.on('wheeldown', () => scrollTrace(3));
    // Resize event: re-render timeline with new pane width (new-trace only)
    if (useNewTrace && opts.timeline && opts.timeline.render) {
        screen.on('resize', () => {
            try {
                const traceWidth = trace.width - 2;
                const result = opts.timeline.render(traceWidth);
                traceRowToNodeMap = result.rowToNodeMap;
                trace.setContent(result.lines.join('\n'));
                screen.render();
            }
            catch { /* silent */ }
        });
    }
    /** Snap the OUTPUT pane back to the live bottom (un-pin). */
    function outputToBottom() {
        userPinnedOutput = false;
        try {
            output.setScrollPerc(100);
            screen.render();
        }
        catch { /* */ }
    }
    // ── Manual input handling (do NOT use blessed's textbox readInput) ──
    // Verified on this terminal: stdin emits EXACTLY ONE keypress per physical key,
    // but blessed's textbox element-keypress path delivers each key to the textbox
    // TWICE ("hheeyy"). So we drive the input value ourselves from the PROGRAM-level
    // keypress stream — `program.emit('keypress')` fires once per physical key
    // (Program.instances == 1) — and use the `input` box purely as a display.
    // Input is an array of CODE POINTS (emoji-safe caret math), not a JS string.
    let inputChars = [];
    let _pickerOpen = false;
    let inputCursor = 0; // caret index into inputChars
    function inputStr() { return inputChars.join(''); }
    function setInput(val, cur) {
        inputChars = Array.from(val ?? '');
        inputCursor = cur == null ? inputChars.length : Math.max(0, Math.min(cur, inputChars.length));
        renderInput();
    }
    function renderInput() {
        // Horizontally WINDOW long lines so the caret stays visible inside the
        // single-line box. Crisp cyan `›` prompt + truly muted gray placeholder when empty.
        const promptGlyph = chalk.cyan.bold('› ');
        const innerW = Math.max(8, input.width - 6); // -2 border, -1 scroll, -3 prompt
        if (inputChars.length === 0) {
            const hint = 'Ask Aither anything…  (/help · /model · Ctrl+T trace)';
            input.setContent(' ' + promptGlyph + chalk.inverse(' ') + chalk.gray(hint.slice(0, Math.max(0, innerW - 2))));
            scheduleRender();
            return;
        }
        let start = 0;
        if (inputCursor > innerW - 2)
            start = inputCursor - (innerW - 2);
        const win = inputChars.slice(start, start + innerW);
        const rel = inputCursor - start;
        const before = win.slice(0, rel).join('');
        const at = win[rel] ?? ' ';
        const after = win.slice(rel + 1).join('');
        const lead = start > 0 ? chalk.gray('‹') : '';
        input.setContent(' ' + promptGlyph + lead + before + chalk.inverse(at) + after);
        scheduleRender();
    }
    const page = () => Math.max(1, output.height - 4);
    function onKey(ch, key) {
        if (_pickerOpen)
            return; // the picker (blessed.list) handles its own keys
        const name = (key && key.name) || '';
        const ctrl = !!(key && key.ctrl);
        if (ctrl && name === 'c') {
            opts.onInterrupt();
            return;
        }
        if (ctrl && name === 't') {
            toggleTrace();
            return;
        }
        if (ctrl && name === 'g') {
            toggleMouse();
            return;
        } // release/grab mouse for copy-paste
        // ── Live overlays (F/N/R/P/S always; A only on an empty line, else line-start) ──
        if (ctrl && name === 'f' && opts.onOverlay) {
            opts.onOverlay('flame');
            return;
        }
        if (ctrl && name === 'n' && opts.onOverlay) {
            opts.onOverlay('neurons');
            return;
        }
        if (ctrl && name === 'r' && opts.onOverlay) {
            opts.onOverlay('reasoning');
            return;
        }
        if (ctrl && name === 'p' && opts.onOverlay) {
            opts.onOverlay('portrait');
            return;
        }
        if (ctrl && name === 'k' && opts.onOverlay) {
            opts.onOverlay('graph');
            return;
        }
        if (ctrl && name === 's' && opts.onOverlay) {
            opts.onOverlay('sessions');
            return;
        }
        if (ctrl && name === 'o' && opts.onOverlay) {
            opts.onOverlay('storage');
            return;
        } // awstorage cockpit
        if (ctrl && name === 'a' && !inputChars.length && opts.onOverlay) {
            opts.onOverlay('affect');
            return;
        }
        // Ctrl+E: toggle all stages (new-trace) or collapse/expand turns (legacy). Empty line only.
        if (ctrl && name === 'e' && !inputChars.length) {
            if (useNewTrace && opts.timeline && opts.timeline.toggleAllStages) {
                opts.timeline.toggleAllStages();
                // Re-render trace with current width
                try {
                    const result = opts.timeline.render(trace.width - 2);
                    traceRowToNodeMap = result.rowToNodeMap;
                    trace.setContent(result.lines.join('\n'));
                    screen.render();
                }
                catch { /* silent */ }
            }
            else {
                toggleAllTurns();
            }
            return;
        }
        // 'e' key: open tool result viewer when trace is focused + most-recent tool exists
        if (!ctrl && name === 'e' && !inputChars.length && useNewTrace && lastToolDetail && showToolResultViewerFn) {
            void showToolResultViewerFn(screen, lastToolDetail);
            return;
        }
        // ── Pane controls ──
        if (name === 'pageup') {
            (key && key.shift) ? scrollTrace(-8) : scrollOutput(-page());
            return;
        }
        if (name === 'pagedown') {
            (key && key.shift) ? scrollTrace(8) : scrollOutput(page());
            return;
        }
        if (ctrl && name === 'up') {
            scrollOutput(-1);
            return;
        }
        if (ctrl && name === 'down') {
            scrollOutput(1);
            return;
        }
        if (ctrl && name === 'left') {
            resizeSplit(-5);
            return;
        } // give the trace pane more room
        if (ctrl && name === 'right') {
            resizeSplit(5);
            return;
        } // give the output pane more room
        // Home/End scroll output (Shift = trace) ONLY on an empty line; otherwise
        // they move the input caret (so editing a typed line works as expected).
        if (name === 'home') {
            if (inputChars.length) {
                inputCursor = 0;
                renderInput();
            }
            else
                (key && key.shift) ? scrollTrace(-99999) : scrollOutput(-99999);
            return;
        }
        if (name === 'end') {
            if (inputChars.length) {
                inputCursor = inputChars.length;
                renderInput();
            }
            else
                (key && key.shift) ? scrollTrace(99999) : outputToBottom();
            return;
        }
        // ── Input line editing (operates on code points) ──
        if (name === 'enter' || name === 'return' || name === 'linefeed') {
            const line = inputStr().trim();
            setInput('');
            if (line === '/' && opts.onSlash) {
                opts.onSlash();
                return;
            }
            if (line)
                opts.onSubmit(line);
            return;
        }
        if (name === 'left') {
            if (inputCursor > 0) {
                inputCursor--;
                renderInput();
            }
            return;
        }
        if (name === 'right') {
            if (inputCursor < inputChars.length) {
                inputCursor++;
                renderInput();
            }
            return;
        }
        if (ctrl && name === 'a') {
            inputCursor = 0;
            renderInput();
            return;
        } // line start (readline)
        if (ctrl && name === 'e') {
            inputCursor = inputChars.length;
            renderInput();
            return;
        } // line end (when input has content)
        if (ctrl && name === 'u') {
            setInput(inputChars.slice(inputCursor).join(''), 0);
            return;
        } // kill to start
        if (ctrl && name === 'k') {
            setInput(inputChars.slice(0, inputCursor).join(''), inputCursor);
            return;
        } // kill to end
        if (ctrl && name === 'w') { // delete word before caret
            const left = Array.from(inputChars.slice(0, inputCursor).join('').replace(/\s*\S+\s*$/, ''));
            setInput(left.join('') + inputChars.slice(inputCursor).join(''), left.length);
            return;
        }
        if (name === 'backspace') {
            if (inputCursor > 0)
                setInput(inputChars.slice(0, inputCursor - 1).concat(inputChars.slice(inputCursor)).join(''), inputCursor - 1);
            return;
        }
        if (name === 'delete') {
            if (inputCursor < inputChars.length)
                setInput(inputChars.slice(0, inputCursor).concat(inputChars.slice(inputCursor + 1)).join(''), inputCursor);
            return;
        }
        if (name === 'up' && opts.onHistory) {
            const v = opts.onHistory('up');
            if (v != null)
                setInput(v);
            return;
        }
        if (name === 'down' && opts.onHistory) {
            const v = opts.onHistory('down');
            if (v != null)
                setInput(v);
            return;
        }
        if (name === 'tab' && opts.onTab) {
            const v = opts.onTab(inputStr());
            if (v != null)
                setInput(v);
            return;
        }
        // Printable character — insert at the caret. Ignore control/meta combos.
        if (ch && typeof ch === 'string' && ch.length >= 1 && ch >= ' ' && !(key && (key.ctrl || key.meta))) {
            const ins = Array.from(ch); // paste may deliver multiple chars at once
            inputChars = inputChars.slice(0, inputCursor).concat(ins, inputChars.slice(inputCursor));
            inputCursor += ins.length;
            renderInput();
            opts.onType?.();
        }
    }
    screen.program.on('keypress', onKey);
    function render() { scheduleRender(); }
    function focusInput() { renderInput(); }
    function destroy() {
        if (renderTimer) {
            clearTimeout(renderTimer);
            renderTimer = null;
        }
        if (avatarTimer) {
            clearInterval(avatarTimer);
            avatarTimer = null;
        }
        if (avatarProtocol === 'kitty' && avatarImageId) {
            try {
                process.stdout.write(clearKittyImage(avatarImageId));
            }
            catch { /* */ }
        }
        avatarOn = false;
        try {
            screen.destroy();
        }
        catch { /* */ }
    }
    // Suspend blessed → run on the real terminal → restore. Mirrors the readline
    // REPL's stdin-listener save/restore so handler ora/inquirer/console all work.
    async function runDetached(label, fn) {
        if (avatarProtocol === 'kitty' && avatarImageId) {
            try {
                process.stdout.write(clearKittyImage(avatarImageId));
            }
            catch { /* */ }
        }
        const program = screen.program;
        const stdin = process.stdin;
        const dataL = stdin.rawListeners('data').slice();
        const keyL = stdin.rawListeners('keypress').slice();
        stdin.removeAllListeners('data');
        stdin.removeAllListeners('keypress');
        try {
            program.disableMouse();
        }
        catch { /* */ }
        program.normalBuffer(); // leave the alt screen → normal terminal (output visible)
        program.showCursor();
        if (stdin.setRawMode)
            try {
                stdin.setRawMode(false);
            }
            catch { /* */ }
        stdin.resume();
        process.stdout.write('\n' + chalk.cyan(`── /${label} ──`) + '\n\n');
        try {
            await fn();
        }
        catch (e) {
            process.stdout.write('\n' + chalk.red(`  Error: ${e?.message || e}`) + '\n');
        }
        process.stdout.write(chalk.dim('\n  ── press Enter to return to AitherShell ──'));
        // fn() may have been an @inquirer prompt flow (interactive commands), which on
        // completion can leave stdin in raw mode AND paused with its own listeners
        // detached — so a plain Enter never produces a 'data' event and the wait hangs
        // (and Ctrl+C, being a raw byte rather than a signal, can't break out either).
        // Re-establish flowing, non-raw, listener-free stdin before waiting so Enter
        // delivers a newline and Ctrl+C raises SIGINT normally.
        stdin.removeAllListeners('data');
        stdin.removeAllListeners('keypress');
        if (stdin.setRawMode)
            try {
                stdin.setRawMode(false);
            }
            catch { /* */ }
        stdin.resume();
        await new Promise((resolve) => {
            const done = () => {
                stdin.removeListener('data', onData);
                process.removeListener('SIGINT', onSig);
                resolve();
            };
            const onData = () => done();
            const onSig = () => done(); // Ctrl+C returns to the shell instead of killing it
            stdin.on('data', onData);
            process.once('SIGINT', onSig);
        });
        // Restore blessed ownership of the terminal.
        stdin.removeAllListeners('data');
        stdin.removeAllListeners('keypress');
        for (const l of dataL)
            stdin.on('data', l);
        for (const l of keyL)
            stdin.on('keypress', l);
        if (stdin.setRawMode)
            try {
                stdin.setRawMode(true);
            }
            catch { /* */ }
        program.alternateBuffer();
        try {
            program.enableMouse();
        }
        catch { /* */ }
        try {
            screen.alloc();
        }
        catch { /* */ }
        screen.render();
        focusInput();
    }
    // Animate portrait frames on the RAW terminal. blessed re-renders SGR through
    // its own attr system and downsamples 24-bit (38;2;r;g;b) to 16/256 colours —
    // which turned the portrait into a flat 4-colour mess. Writing raw ANSI to the
    // real terminal (like runDetached) lets Windows Terminal render true 24-bit,
    // and a frame loop makes it alive. Any keystroke closes + restores blessed.
    async function showPortraitFrames(frames, intervalMs = 600) {
        if (!frames.length)
            return;
        const program = screen.program;
        const stdin = process.stdin;
        const dataL = stdin.rawListeners('data').slice();
        const keyL = stdin.rawListeners('keypress').slice();
        stdin.removeAllListeners('data');
        stdin.removeAllListeners('keypress');
        try {
            program.disableMouse();
        }
        catch { /* */ }
        program.normalBuffer();
        process.stdout.write('\x1b[2J\x1b[?25l'); // clear + hide cursor
        let i = 0;
        const draw = () => {
            const frame = frames[i % frames.length];
            i++;
            // Clamp to the screen height: header takes 2 rows, keep 1 margin. A frame taller than the
            // terminal would overflow past \x1b[H and SCROLL on every redraw (the "spam down the screen"
            // bug) — truncating guarantees the animation redraws in place.
            const maxRows = Math.max(2, (process.stdout.rows || 40) - 3);
            const shown = frame.length > maxRows ? frame.slice(0, maxRows) : frame;
            // Home, header, frame, then clear-to-end (erases a taller previous frame).
            process.stdout.write('\x1b[H' + chalk.dim(' Aither  ·  any key to close') + '\r\n\r\n'
                + shown.join('\r\n') + '\x1b[J');
        };
        draw();
        const timer = frames.length > 1 ? setInterval(draw, intervalMs) : null;
        if (stdin.setRawMode)
            try {
                stdin.setRawMode(true);
            }
            catch { /* */ }
        stdin.resume();
        await new Promise((resolve) => {
            const onData = () => { stdin.removeListener('data', onData); resolve(); };
            stdin.on('data', onData);
        });
        if (timer)
            clearInterval(timer);
        process.stdout.write('\x1b[?25h'); // show cursor
        // Restore blessed ownership (mirror runDetached).
        stdin.removeAllListeners('data');
        stdin.removeAllListeners('keypress');
        for (const l of dataL)
            stdin.on('data', l);
        for (const l of keyL)
            stdin.on('keypress', l);
        if (stdin.setRawMode)
            try {
                stdin.setRawMode(true);
            }
            catch { /* */ }
        program.alternateBuffer();
        try {
            program.enableMouse();
        }
        catch { /* */ }
        try {
            screen.alloc();
        }
        catch { /* */ }
        screen.render();
        focusInput();
    }
    // ── Persistent truecolor avatar pane (opt-in) ─────────────────
    // blessed downsamples 24-bit colour, so to keep Aither TRUECOLOR while chatting we paint her
    // as a raw region in the top-right corner and repaint after every blessed render (blessed's
    // repaint would otherwise overwrite the region). Opt-in + fully guarded so it can never tear
    // the session down; when off it's a no-op and the normal TUI is untouched.
    let avatarFrames = [];
    let avatarNativeFrames = [];
    let avatarIdx = 0;
    let avatarOn = false;
    let avatarTimer = null;
    let avatarPainting = false;
    let avatarSpeaking = null;
    let avatarTalkFrames = [];
    let avatarTalkNativeFrames = [];
    let avatarProtocol = 'halfblock';
    let avatarImageId = 4242;
    let avatarCaption = null;
    let avatarTick = 0;
    // The exact physical rectangle last painted (1-based topRow/col, width, line count).
    let avatarRect = null;
    function activeAvatarState() {
        const talking = (() => { try {
            return !!avatarSpeaking?.();
        }
        catch {
            return false;
        } })();
        if (talking && avatarTalkFrames.length) {
            return { frames: avatarTalkFrames, natives: avatarTalkNativeFrames };
        }
        return { frames: avatarFrames, natives: avatarNativeFrames };
    }
    function currentAvatarLayout(screenCols, requested) {
        return traceVisible
            ? avatarLayout(screenCols, requested)
            : avatarLayoutWhenTraceHidden(screenCols, requested);
    }
    /**
     * Widest dockable avatar. Reserves columns from whichever pane owns the right edge
     * (trace when visible, output when trace is hidden) so the avatar NEVER overlaps text.
     */
    function maxAvatarCols() {
        const cols = Number(screen.width) || process.stdout.columns || 100;
        return currentAvatarLayout(cols, Number.MAX_SAFE_INTEGER).avatarCols;
    }
    function reserveAvatarColumns(cols) {
        try {
            reservedAvatarCols = cols;
            applySplit();
            screen.render();
        }
        catch { /* layout is best-effort — never break the TUI over the avatar */ }
    }
    function eraseAvatarCells() {
        if (avatarProtocol === 'kitty' && avatarImageId) {
            try {
                process.stdout.write(clearKittyImage(avatarImageId));
            }
            catch { /* */ }
        }
        if (!avatarRect)
            return;
        const { topRow, startCol, w, lines } = avatarRect;
        try {
            let out = '\x1b7\x1b[?25l';
            for (let r = 0; r < lines; r++) {
                out += '\x1b[' + (topRow + r) + ';' + startCol + 'H' + ' '.repeat(w);
            }
            out += '\x1b8';
            process.stdout.write(out);
        }
        catch { /* */ }
        try {
            screen.clearRegion(startCol - 1, startCol - 1 + w, topRow - 1, topRow - 1 + lines);
        }
        catch { /* */ }
        avatarRect = null;
    }
    function paintAvatar() {
        // Never paint over an open full-screen overlay, command picker, or editor!
        if (!avatarOn || !avatarFrames.length || avatarPainting || _pickerOpen)
            return;
        avatarPainting = true;
        try {
            const { frames, natives } = activeAvatarState();
            const idx = avatarIdx % frames.length;
            const frame = frames[idx] || [];
            const nativePayload = natives[idx] ?? null;
            const cols = Number(screen.width) || process.stdout.columns || 100;
            const rows = Number(screen.height) || process.stdout.rows || 40;
            const first = frame.find(l => l.length) || '';
            const w = first.replace(/\x1b\[[0-9;]*m/g, '').length || 20;
            const geom = currentAvatarLayout(cols, w);
            if (geom.avatarCols <= 0)
                return;
            const startCol = geom.avatarStartCol;
            const topRow = AVATAR_TOP_ROW; // row 2: NEVER overwrite row 1 statusBar
            // Leave room for the top statusBar (1), bottom status + input (4), and 1 caption row.
            const maxImgLines = Math.min(frame.length, Math.max(1, rows - paneBottom - topRow - 1));
            const captionRaw = (() => { try {
                return avatarCaption?.() || '';
            }
            catch {
                return '';
            } })();
            const totalLines = maxImgLines + (captionRaw ? 1 : 0);
            avatarRect = { topRow, startCol, w: geom.avatarCols, lines: totalLines };
            let out = '\x1b7\x1b[?25l';
            if (nativePayload && avatarProtocol !== 'halfblock') {
                out += `\x1b[${topRow};${startCol}H` + nativePayload;
            }
            else {
                for (let r = 0; r < maxImgLines; r++) {
                    out += `\x1b[${topRow + r};${startCol}H` + frame[r] + '\x1b[0m';
                }
            }
            if (captionRaw) {
                const capRow = topRow + maxImgLines;
                const clipped = fitText(captionRaw, Math.max(4, geom.avatarCols));
                const pad = ' '.repeat(Math.max(0, geom.avatarCols - clipped.replace(/\x1b\[[0-9;]*m/g, '').length));
                out += `\x1b[${capRow};${startCol}H\x1b[0m` + chalk.dim(clipped) + pad + '\x1b[0m';
            }
            out += '\x1b8';
            process.stdout.write(out);
        }
        catch { /* never let the avatar break the TUI */ }
        finally {
            avatarPainting = false;
        }
    }
    // Repaint after blessed renders (blessed clobbers the corner otherwise).
    try {
        screen.on('render', () => { if (avatarOn && !_pickerOpen)
            setImmediate(paintAvatar); });
    }
    catch { /* */ }
    try {
        screen.on('resize', () => { if (avatarOn) {
            applySplit();
            setImmediate(paintAvatar);
        } });
    }
    catch { /* */ }
    function setAvatarPane(frames, opts) {
        try {
            if (frames && frames.length) {
                avatarFrames = frames;
                avatarIdx = 0;
                avatarOn = true;
                avatarSpeaking = opts?.isSpeaking ?? avatarSpeaking;
                if (opts && 'talkFrames' in opts)
                    avatarTalkFrames = opts.talkFrames ?? [];
                if (opts && 'nativeFrames' in opts)
                    avatarNativeFrames = opts.nativeFrames ?? [];
                if (opts && 'talkNativeFrames' in opts)
                    avatarTalkNativeFrames = opts.talkNativeFrames ?? [];
                if (opts?.protocol)
                    avatarProtocol = opts.protocol;
                if (opts?.imageId != null)
                    avatarImageId = opts.imageId;
                if (opts && 'caption' in opts)
                    avatarCaption = opts.caption ?? null;
                const first = frames.find(l => l.length)?.[0] ?? '';
                reserveAvatarColumns(first.replace(/\x1b\[[0-9;]*m/g, '').length || 20);
                if (!avatarTimer && (frames.length > 1 || avatarTalkFrames.length > 1)) {
                    avatarTimer = setInterval(() => {
                        if (_pickerOpen)
                            return;
                        avatarTick++;
                        const speaking = (() => { try {
                            return !!avatarSpeaking?.();
                        }
                        catch {
                            return false;
                        } })();
                        if (speaking || avatarTick % 3 === 0) {
                            avatarIdx++;
                            paintAvatar();
                        }
                    }, 120);
                }
                paintAvatar();
            }
            else {
                avatarOn = false;
                avatarFrames = [];
                avatarTalkFrames = [];
                avatarNativeFrames = [];
                avatarTalkNativeFrames = [];
                if (avatarTimer) {
                    clearInterval(avatarTimer);
                    avatarTimer = null;
                }
                eraseAvatarCells();
                reserveAvatarColumns(null);
                try {
                    screen.render();
                }
                catch { /* */ }
            }
        }
        catch {
            avatarOn = false;
        }
        return avatarOn;
    }
    // ── Command picker overlay (native blessed.list — no inquirer) ──
    function pickerOpen() { return _pickerOpen; }
    function showPicker(title, items, initialFilter = '') {
        return new Promise((resolve) => {
            _pickerOpen = true;
            let filter = initialFilter;
            const box = blessed.list({
                parent: screen, label: ` ${title} `, border: 'line',
                top: 'center', left: 'center', width: '70%', height: '80%',
                keys: true, mouse: true, tags: false, // no vi: letters are for type-to-filter
                scrollbar: { ch: ' ', inverse: true },
                style: { selected: { bg: 'cyan', fg: 'black' }, border: { fg: 'cyan' }, label: { fg: 'cyan' }, item: { fg: 'white' } },
            });
            let view = [];
            function refresh() {
                const term = filter.trim().toLowerCase();
                view = items.filter(it => {
                    if (it.separator)
                        return !term; // hide separators while filtering
                    if (!term)
                        return true;
                    return it.value.toLowerCase().includes(term)
                        || it.label.toLowerCase().includes(term)
                        || (it.description || '').toLowerCase().includes(term);
                });
                box.setItems(view.map(it => it.separator
                    ? `  ${it.label}`
                    : `  ${it.label}${it.description ? '  —  ' + it.description : ''}`));
                box.setLabel(` ${title}${filter ? '  /' + filter : ''} `);
                // Select the first non-separator row.
                const firstReal = view.findIndex(it => !it.separator);
                if (firstReal >= 0)
                    box.select(firstReal);
                screen.render();
            }
            function close(result) {
                _pickerOpen = false;
                try {
                    box.destroy();
                }
                catch { /* */ }
                screen.render();
                focusInput();
                resolve(result);
            }
            box.on('select', (_item, idx) => {
                const it = view[idx];
                if (it && !it.separator)
                    close(it.value);
            });
            box.key(['escape', 'C-c'], () => close(null));
            box.key(['backspace'], () => { filter = filter.slice(0, -1); refresh(); });
            box.on('keypress', (ch, key) => {
                if (!key)
                    return;
                if (key.name === 'enter' || key.name === 'return' || key.name === 'up' || key.name === 'down'
                    || key.name === 'pageup' || key.name === 'pagedown' || key.name === 'escape'
                    || key.name === 'backspace' || key.name === 'tab')
                    return;
                if (ch && ch.length === 1 && ch >= ' ') {
                    filter += ch;
                    refresh();
                }
            });
            refresh();
            box.focus();
            screen.render();
        });
    }
    // ── Document viewer overlay (full-screen scrollable box) ──────
    // Reuses the _pickerOpen guard so the main keypress handler stands down while
    // the viewer owns the keyboard. Content is pre-rendered (markdown/code/text +
    // chalk ANSI); blessed parses the SGR colour codes itself. Images do NOT come
    // through here — they render via runDetached so 24-bit colour isn't downsampled.
    let viewerBox = null; // Store reference for live updates
    let viewerRedraw = null;
    function showViewer(title, lines, vopts = {}) {
        return new Promise((resolve) => {
            _pickerOpen = true;
            const canType = typeof vopts.onSubmit === 'function';
            const baseHint = '↑↓/PgUp/PgDn scroll · g/G top/bottom · q/Esc close';
            const box = blessed.box({
                parent: screen,
                label: ` ${title}  —  ${canType ? 'i type · ' : ''}${baseHint} `,
                border: 'line', top: 0, left: 0, width: '100%', height: '100%',
                tags: false, scrollable: true, alwaysScroll: true, keys: true, mouse: true,
                scrollbar: { ch: ' ', inverse: true }, wrap: true,
                style: { border: { fg: 'cyan' }, label: { fg: 'cyan' } },
            });
            viewerBox = box; // Store for updateViewer
            // The input line is driven from the PROGRAM keypress stream (same reason as the
            // editor: blessed's textarea double-delivers keys on this terminal). While typing,
            // every box key binding stands down so `q` or `j` is a letter, not a command.
            let typing = false;
            let draft = '';
            let status = '';
            let body = lines;
            const redraw = (next) => {
                if (next)
                    body = next;
                const tail = [];
                if (canType && (typing || status)) {
                    tail.push('');
                    if (status)
                        tail.push(chalk.dim(`  ${status}`));
                    if (typing)
                        tail.push(chalk.cyan('› ') + draft + chalk.inverse(' ')
                            + chalk.dim(`   Enter send · Esc cancel${vopts.inputHint ? ` · ${vopts.inputHint}` : ''}`));
                }
                try {
                    box.setContent([...body, ...tail].join('\n'));
                }
                catch { /* */ }
                if (typing) {
                    try {
                        box.setScrollPerc(100);
                    }
                    catch { /* */ }
                }
                screen.render();
            };
            viewerRedraw = redraw;
            box.setContent(lines.join('\n'));
            function inputKey(ch, key) {
                if (!typing)
                    return;
                const name = (key && key.name) || '';
                if (name === 'escape') {
                    draft = '';
                    // Leave typing on the NEXT tick: the box's own escape binding sees this same
                    // key after us and must not read it as "close the viewer".
                    setImmediate(() => { typing = false; redraw(); });
                    return;
                }
                if (name === 'enter' || name === 'return') {
                    const text = draft.trim();
                    draft = '';
                    setImmediate(() => { typing = false; redraw(); });
                    if (!text)
                        return;
                    status = 'sending…';
                    redraw();
                    void vopts.onSubmit(text).then((msg) => { status = msg; redraw(); }, (e) => { status = `steer failed: ${e instanceof Error ? e.message : String(e)}`; redraw(); });
                    return;
                }
                if (name === 'backspace') {
                    draft = Array.from(draft).slice(0, -1).join('');
                    redraw();
                    return;
                }
                if (ch && typeof ch === 'string' && ch >= ' ' && !(key && (key.ctrl || key.meta))) {
                    draft += ch.replace(/[\r\n]+/g, ' ');
                    redraw();
                }
            }
            if (canType)
                screen.program.on('keypress', inputKey);
            function close() {
                if (canType)
                    screen.program.removeListener('keypress', inputKey);
                _pickerOpen = false;
                viewerBox = null; // Clear reference
                viewerRedraw = null;
                try {
                    box.destroy();
                }
                catch { /* */ }
                screen.render();
                focusInput();
                resolve();
            }
            const idle = (fn) => () => { if (!typing)
                fn(); };
            const vpage = () => Math.max(1, box.height - 3);
            box.key(['q', 'escape', 'C-c'], idle(() => close()));
            box.key(['up', 'k'], idle(() => { box.scroll(-1); screen.render(); }));
            box.key(['down', 'j'], idle(() => { box.scroll(1); screen.render(); }));
            box.key(['pageup'], idle(() => { box.scroll(-vpage()); screen.render(); }));
            box.key(['pagedown', 'space'], idle(() => { box.scroll(vpage()); screen.render(); }));
            box.key(['g', 'home'], idle(() => { box.scrollTo(0); screen.render(); }));
            box.key(['G', 'end'], idle(() => { box.setScrollPerc(100); screen.render(); }));
            if (canType) {
                // Enter typing on the NEXT tick, whichever listener runs first: the input
                // listener must see this same `i` with typing still false, or it would
                // become the first letter of the draft.
                box.key(['i', '>'], idle(() => { setImmediate(() => { typing = true; status = ''; redraw(); }); }));
            }
            box.on('wheelup', () => { box.scroll(-3); screen.render(); });
            box.on('wheeldown', () => { box.scroll(3); screen.render(); });
            box.focus();
            screen.render();
        });
    }
    /** Update the content of a live viewer (called from polling, no-op if closed). */
    function updateViewer(lines) {
        if (viewerBox && viewerRedraw) {
            try {
                viewerRedraw(lines);
            }
            catch { /* */ }
        }
    }
    // ── Document editor overlay (notepad/vim-lite, manual keypresses) ─────
    // A real multi-line editor. We drive it from the PROGRAM keypress stream (same
    // reason as the main input box: blessed's textarea double-delivers keys on this
    // terminal). Lines are stored as code-point arrays so emoji/CJK caret maths is
    // correct. While open, _pickerOpen suppresses the main onKey handler and a
    // dedicated keypress listener owns the keyboard until the user quits.
    function showEditor(title, initialText, onSave) {
        return new Promise((resolve) => {
            _pickerOpen = true;
            const lines = (initialText.length ? initialText.replace(/\r\n/g, '\n').split('\n') : [''])
                .map((l) => Array.from(l));
            let cr = 0; // cursor row
            let cc = 0; // cursor col (code-point index)
            let top = 0; // first visible row (vertical scroll)
            let dirty = false;
            let msg = ''; // transient status message
            let confirmingQuit = false;
            const box = blessed.box({
                parent: screen, border: 'line', top: 0, left: 0, width: '100%', height: '100%',
                tags: false, style: { border: { fg: 'yellow' }, label: { fg: 'yellow' } },
            });
            const innerH = () => Math.max(1, box.height - 2);
            const innerW = () => Math.max(20, box.width - 2);
            const gutterW = () => String(lines.length).length;
            function setLabel() {
                const flag = dirty ? chalk.red(' ●') : '';
                const pos = `${cr + 1}:${cc + 1}`;
                const hint = confirmingQuit
                    ? chalk.red('unsaved — ^Q again to discard, ^S to save')
                    : chalk.dim('^S save · ^Q/Esc quit · arrows move · Enter newline');
                const note = msg ? '  ' + chalk.green(msg) : '';
                try {
                    box.setLabel(` ${title}${flag}  ${chalk.dim(pos)}  ${hint}${note} `);
                }
                catch { /* */ }
            }
            function clampView() {
                if (cr < top)
                    top = cr;
                if (cr >= top + innerH())
                    top = cr - innerH() + 1;
                if (top < 0)
                    top = 0;
            }
            function render() {
                clampView();
                const g = gutterW();
                const avail = innerW() - (g + 3); // gutter "NNN │ "
                const out = [];
                for (let r = top; r < Math.min(lines.length, top + innerH()); r++) {
                    const isCur = r === cr;
                    const cps = lines[r];
                    // Horizontal window so the caret stays visible on long lines.
                    let start = 0;
                    if (isCur && cc > avail - 1)
                        start = cc - (avail - 1);
                    const slice = cps.slice(start, start + avail);
                    const gutter = chalk.dim(String(r + 1).padStart(g, ' ') + ' │ ');
                    if (isCur) {
                        const rel = cc - start;
                        const before = slice.slice(0, rel).join('');
                        const atCh = slice[rel] ?? ' ';
                        const after = slice.slice(rel + 1).join('');
                        const lead = start > 0 ? chalk.dim('‹') : '';
                        out.push(gutter + lead + before + chalk.inverse(atCh) + after);
                    }
                    else {
                        out.push(gutter + slice.join(''));
                    }
                }
                try {
                    box.setContent(out.join('\n'));
                }
                catch { /* */ }
                setLabel();
                scheduleRender();
            }
            function curLine() { return lines[cr]; }
            async function doSave() {
                const text = lines.map((l) => l.join('')).join('\n');
                const err = await onSave(text);
                if (err) {
                    msg = '';
                    setLabel();
                    try {
                        box.setLabel(` ${title}  ${chalk.red('save failed: ' + err)} `);
                    }
                    catch { /* */ }
                    scheduleRender();
                }
                else {
                    dirty = false;
                    confirmingQuit = false;
                    msg = 'saved';
                    render();
                    setTimeout(() => { msg = ''; setLabel(); scheduleRender(); }, 1500);
                }
            }
            function close() {
                screen.program.removeListener('keypress', editorKey);
                _pickerOpen = false;
                try {
                    box.destroy();
                }
                catch { /* */ }
                screen.render();
                focusInput();
                resolve();
            }
            function editorKey(ch, key) {
                const name = (key && key.name) || '';
                const ctrl = !!(key && key.ctrl);
                // Save / quit.
                if (ctrl && name === 's') {
                    void doSave();
                    return;
                }
                if ((ctrl && name === 'q') || name === 'escape') {
                    if (dirty && !confirmingQuit) {
                        confirmingQuit = true;
                        setLabel();
                        scheduleRender();
                        return;
                    }
                    close();
                    return;
                }
                confirmingQuit = false;
                // Navigation.
                if (name === 'up') {
                    if (cr > 0) {
                        cr--;
                        cc = Math.min(cc, curLine().length);
                    }
                    render();
                    return;
                }
                if (name === 'down') {
                    if (cr < lines.length - 1) {
                        cr++;
                        cc = Math.min(cc, curLine().length);
                    }
                    render();
                    return;
                }
                if (name === 'left') {
                    if (cc > 0)
                        cc--;
                    else if (cr > 0) {
                        cr--;
                        cc = curLine().length;
                    }
                    render();
                    return;
                }
                if (name === 'right') {
                    if (cc < curLine().length)
                        cc++;
                    else if (cr < lines.length - 1) {
                        cr++;
                        cc = 0;
                    }
                    render();
                    return;
                }
                if (name === 'home') {
                    cc = 0;
                    render();
                    return;
                }
                if (name === 'end') {
                    cc = curLine().length;
                    render();
                    return;
                }
                if (name === 'pageup') {
                    cr = Math.max(0, cr - innerH());
                    cc = Math.min(cc, curLine().length);
                    render();
                    return;
                }
                if (name === 'pagedown') {
                    cr = Math.min(lines.length - 1, cr + innerH());
                    cc = Math.min(cc, curLine().length);
                    render();
                    return;
                }
                // Editing.
                if (name === 'enter' || name === 'return' || name === 'linefeed') {
                    const cur = curLine();
                    const tail = cur.slice(cc);
                    lines[cr] = cur.slice(0, cc);
                    lines.splice(cr + 1, 0, tail);
                    cr++;
                    cc = 0;
                    dirty = true;
                    render();
                    return;
                }
                if (name === 'backspace') {
                    if (cc > 0) {
                        curLine().splice(cc - 1, 1);
                        cc--;
                        dirty = true;
                    }
                    else if (cr > 0) {
                        const cur = lines.splice(cr, 1)[0];
                        cc = lines[cr - 1].length;
                        lines[cr - 1] = lines[cr - 1].concat(cur);
                        cr--;
                        dirty = true;
                    }
                    render();
                    return;
                }
                if (name === 'delete') {
                    if (cc < curLine().length) {
                        curLine().splice(cc, 1);
                        dirty = true;
                    }
                    else if (cr < lines.length - 1) {
                        const next = lines.splice(cr + 1, 1)[0];
                        lines[cr] = curLine().concat(next);
                        dirty = true;
                    }
                    render();
                    return;
                }
                if (name === 'tab') {
                    curLine().splice(cc, 0, ' ', ' ');
                    cc += 2;
                    dirty = true;
                    render();
                    return;
                }
                // Printable insert (paste may deliver several chars; respects newlines).
                if (ch && typeof ch === 'string' && ch.length >= 1 && ch >= ' ' && !(key && (key.ctrl || key.meta))) {
                    for (const c of Array.from(ch)) {
                        curLine().splice(cc, 0, c);
                        cc++;
                    }
                    dirty = true;
                    render();
                    return;
                }
                // Multi-line paste arriving as a chunk with embedded newlines.
                if (ch && typeof ch === 'string' && ch.includes('\n')) {
                    for (const c of Array.from(ch)) {
                        if (c === '\n') {
                            const tail = curLine().slice(cc);
                            lines[cr] = curLine().slice(0, cc);
                            lines.splice(cr + 1, 0, tail);
                            cr++;
                            cc = 0;
                        }
                        else if (c >= ' ') {
                            curLine().splice(cc, 0, c);
                            cc++;
                        }
                    }
                    dirty = true;
                    render();
                    return;
                }
            }
            screen.program.on('keypress', editorKey);
            render();
        });
    }
    renderInput();
    screen.render();
    /** Set the timeline instance for new-trace rendering (called after renderer creation). */
    function setTimeline(timeline) {
        if (useNewTrace && timeline) {
            opts.timeline = timeline;
        }
    }
    return {
        screen, input, appendOutput, outputLine, markCheckpoint, replaceOutputFrom, prependOutput,
        traceLine, startTraceTurn, finishTraceTurn, setStatus, setStatusBar, setTracePanel, getTraceWidth, getOutputWidth, setTraceRowToNodeMap, setOutputLabel, clearPanes, toggleTrace, isTraceVisible: () => traceVisible, render, focusInput, destroy,
        setPendingFollowups, getPendingFollowups,
        pickerOpen, showPicker, showViewer, updateViewer, showEditor, runDetached, setTimeline, showPortraitFrames,
        setAvatarPane, maxAvatarCols,
    };
}
