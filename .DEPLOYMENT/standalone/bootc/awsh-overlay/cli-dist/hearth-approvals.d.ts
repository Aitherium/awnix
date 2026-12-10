/**
 * `awsh hearth` -- the owner's Hearth approval cards, in the terminal.
 *
 * Measured 2026-10-13: the owner typed a line at the omnibox, the orchestrator asked Hearth
 * to open an article, and the reply only said "code 9c424891". The card that had to be
 * answered surfaced in the phone app and nowhere else. Now:
 *
 *   - after a one-shot / omnibox turn, any card that turn left waiting is printed with the
 *     exact lines that answer it (`printNewPendingAfterTurn`);
 *   - `awsh hearth` lists what waits; `awsh hearth approve <code>` / `deny <code>` answers it
 *     through the gateway's `hearth_approve`, as the signed-in owner.
 *
 * Only a PERSON allows: `approve` shows the full card and needs "yes" typed at an
 * interactive terminal. With no TTY (a script, an agent driving the shell) it refuses and
 * runs nothing. `deny` runs nothing either way, so it needs no prompt.
 */
export interface HearthPending {
    code: string;
    summary: string;
    detail?: Record<string, unknown>;
}
/** Calls one gateway tool and returns its parsed JSON value (or throws). */
export type ToolCaller = (name: string, args: Record<string, unknown>) => Promise<any>;
export interface HearthIO {
    call: ToolCaller;
    out: (line: string) => void;
    isTTY: boolean;
    /** Ask the person one question; resolves with what they typed. */
    ask: (question: string) => Promise<string>;
}
/** The parsed value of an MCP `{content, isError}` result. */
export declare function parseToolResult(res: any): any;
export declare function pendingApprovals(call: ToolCaller): Promise<HearthPending[]>;
/** The lines that show one waiting card and how to answer it here. */
export declare function pendingLines(cards: HearthPending[]): string[];
/** `awsh hearth [pending | approve <code> | deny <code>]`. Returns the exit code. */
export declare function runHearthCommand(argv: string[], io: HearthIO): Promise<number>;
/**
 * After one turn: print each card the turn left waiting that was not waiting before it
 * started. ``before`` is the list read as the turn began; a failed read prints nothing (a
 * terminal answer must never fail because Hearth could not be asked).
 */
export declare function printNewPendingAfterTurn(call: ToolCaller, before: Promise<HearthPending[] | null>, out: (line: string) => void): Promise<void>;
/** Resolve within ``ms`` or give ``fallback`` -- a turn's exit never waits on Hearth. */
export declare function withTimeout<T>(p: Promise<T>, ms: number, fallback: T): Promise<T>;
