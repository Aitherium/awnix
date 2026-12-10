/**
 * agent-fairy.ts — the agent's fairy in the terminal: its name in its own colour.
 *
 * Owner, 2026-11-09: agent fairies follow the owner from the desktop to the terminal to
 * the browser. The desk fairy (Aitherium/awdesk agent-fairy.cjs), the aitherium.com web
 * fairy (AitherVeil agent-fairy.ts) and the Discord bots wear one palette,
 * AitherOS/config/agent-fairies.json; awsh carries it verbatim in
 * agent-fairies.generated.ts (check_agent_fairy_palette.py AFP001 fails on drift).
 *
 * Colour is plain 24-bit ANSI (ESC[38;2;r;g;bm), and only when it can land: NO_COLOR set
 * (https://no-color.org), TERM=dumb, or a stream that is not a TTY gets the bare text.
 *
 * PURE apart from reading the env/stream it is handed: no IO, no chalk (chalk's own
 * level detection would ignore the palette's exact hex on a 256-colour guess).
 */
export interface TerminalFairy {
    /** Palette key ("lyra"), or the default agent's key for an unknown name. */
    agent: string;
    /** Display name ("Lyra"). An unknown agent keeps its own name, in the default colour. */
    label: string;
    /** #rrggbb from the palette. */
    color: string;
    /** True when the name resolved to a palette agent. */
    known: boolean;
}
/** The fairy glyph. One column wide in every terminal font that has it. */
export declare const FAIRY_GLYPH = "\u2726";
/** "Lyra", "@demi", "aither-demiurge" -> a palette key, or '' when none matches. */
export declare function normalizeAgent(name: unknown): string;
/** The fairy for an agent name. Unknown/empty -> the default agent's colour. */
export declare function fairyFor(name: unknown): TerminalFairy;
/** Whether colour can be written to this stream (NO_COLOR, TERM=dumb, non-TTY -> no). */
export declare function colorEnabled(stream?: {
    isTTY?: boolean;
} | undefined, env?: Record<string, string | undefined>): boolean;
/** "#8b5cf6" -> "\x1b[38;2;139;92;246m". */
export declare function truecolor(hex: string): string;
/**
 * "✦ Lyra" in Lyra's violet (reset to the default foreground after), or the bare
 * "✦ Lyra" when colour is off.
 */
export declare function fairyTag(name: unknown, opts?: {
    color?: boolean;
}): string;
