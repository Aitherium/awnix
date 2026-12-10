/**
 * stream-pump — Unix-style job control (Ctrl+Z / /fg) for a live SSE stream.
 *
 * The foreground chat used to consume its stream with a bare `for await`, so the
 * only way out of a running turn was Ctrl+C, which ABORTS it. Job control needs
 * the stream to keep running while the renderer goes away. A StreamPump owns
 * the ONE consumer of the stream and fans each event to whichever sink is
 * attached right now:
 *
 *   - foreground: the renderer is the sink; `waitForeground()` resolves
 *     'done' when the stream ends, or 'detached' the moment Ctrl+Z detaches it.
 *   - background: no sink; events are only recorded (jobs.ts reads them).
 *   - `/fg`: `attach()` replays every recorded event into a fresh renderer and
 *     then follows the live stream again.
 *
 * The SSE connection is never closed by a detach — only the renderer detaches.
 * Dependency-free on purpose so it is unit-tested without a terminal.
 */
/** Structural stand-in for client.SSEEvent — keeps this module import-free. */
export interface PumpEvent {
    type: string;
    data: any;
}
export type PumpSink = (event: PumpEvent) => void;
export type ForegroundOutcome = 'done' | 'detached';
export declare class StreamPump {
    /** Every event seen so far, in order — the replay log for `/fg`. */
    readonly events: PumpEvent[];
    /** Resolves when the stream ends (normally or with an error). Never rejects. */
    readonly finished: Promise<void>;
    private sink;
    private _done;
    private _error;
    private waiter;
    constructor(stream: AsyncIterable<PumpEvent>, sink?: PumpSink | null);
    get done(): boolean;
    get error(): unknown;
    get attached(): boolean;
    private run;
    /**
     * Wait while attached. Resolves 'done' when the stream ends, 'detached' when
     * `detach()` is called first; rejects with the stream's error (e.g. an
     * AbortError from Ctrl+C) exactly as the old `for await` loop threw it.
     */
    waitForeground(): Promise<ForegroundOutcome>;
    /** Ctrl+Z: drop the sink, keep consuming. Returns false once the stream ended. */
    detach(): boolean;
    /** `/fg`: replay the recorded events into `sink`, then follow the live stream. */
    attach(sink: PumpSink): void;
}
/** The subset of a readline Interface the binder touches. */
export interface SuspendReadline {
    on(event: 'SIGTSTP', listener: () => void): unknown;
    removeListener(event: 'SIGTSTP', listener: () => void): unknown;
}
/** The subset of process.stdin the binder touches. */
export interface SuspendStdin {
    on(event: 'keypress', listener: (str: unknown, key: any) => void): unknown;
    removeListener(event: 'keypress', listener: (str: unknown, key: any) => void): unknown;
}
/**
 * Route Ctrl+Z to `onSuspend` for the duration of a foreground task; returns
 * the unbind. Bound only while a task runs, so Ctrl+Z at an idle prompt keeps
 * the terminal's own behaviour (readline suspends the process when no SIGTSTP
 * listener exists).
 *
 * Node's readline emits 'SIGTSTP' on Ctrl+Z on POSIX but swallows the key on
 * win32, so there the raw keypress (ctrl + 'z') is the signal instead.
 */
export declare function bindSuspendKey(rl: SuspendReadline, stdin: SuspendStdin, platform: string, onSuspend: () => void): () => void;
