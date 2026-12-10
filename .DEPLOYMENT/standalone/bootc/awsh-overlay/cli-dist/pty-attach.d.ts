/**
 * pty-attach — put THIS terminal on a daemon-owned pty session.
 *
 * `aither claude` (no task) spawns Claude Code as a `claude-tty` harness session and
 * attaches here: the real TUI, permission prompts and all, rendered from the daemon's
 * SSE stream; every keystroke forwarded verbatim to POST /sessions/{id}/input. The
 * daemon owns the pty, so a steer addressed to the session (a voice line from the desk,
 * `/tell`, an awsh_say from another agent) lands NOW rather than at the next turn
 * boundary — and closing this terminal does not end the session. Ctrl+] detaches;
 * `aither harness attach --pty <id>` re-attaches.
 *
 * Deliberately a CLIENT of the daemon, exactly like the Veil AitherShell app
 * (`components/os/apps/aithershell.tsx`: xterm `onData` -> /input, ResizeObserver ->
 * /resize, `text.delta` -> the terminal). A pty of awsh's own (node-pty) would make the
 * tab just another discovered session nothing can type into — the exact state this
 * exists to end. The pure helpers are exported for the tests; the I/O lives in attachPty.
 */
/** Ctrl+] — the detach key, same as telnet's escape. Not Ctrl-C: that must reach Claude. */
export declare const DETACH_BYTE = 29;
export declare function isDetachKey(byte: number): boolean;
/** One stdin chunk -> what to forward, and whether the detach key was pressed. */
export declare function splitKeystrokes(chunk: Buffer): {
    text: string;
    detach: boolean;
};
/** The daemon's ResizeInput. Defaults to 24x80 when the stream is not a terminal. */
export declare function resizePayload(rows?: number, cols?: number): {
    rows: number;
    cols: number;
};
export interface SseEvent {
    kind: string;
    data: any;
}
/**
 * Incremental SSE parser for the daemon's `event: <kind>\ndata: <json>\n\n` frames.
 * Keeps a carry-over between chunks so a frame split across reads is not lost, and
 * skips `: keepalive` comments. Pure: returns the parsed events and the new carry.
 */
export declare function parseSse(chunk: string, carry?: string): {
    events: SseEvent[];
    carry: string;
};
export interface AttachOptions {
    since?: number;
    stdin?: NodeJS.ReadStream;
    stdout?: NodeJS.WriteStream;
    stderr?: NodeJS.WriteStream;
    fetchImpl?: typeof fetch;
}
/**
 * Attach the current terminal to session `id`. Resolves with an exit code:
 * 0 on detach (session still alive) or when the session exits cleanly, the
 * session's exit code otherwise. Never throws for a dead stream — it says so.
 */
export declare function attachPty(id: string, opts?: AttachOptions): Promise<number>;
