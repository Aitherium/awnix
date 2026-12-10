/** Seconds of audio per push — long enough for a sentence, short enough to feel immediate. */
export declare const DEFAULT_SECONDS = 6;
export interface ListenResult {
    ok: boolean;
    heard: string;
    steered?: string;
    seq?: number;
    error?: string;
}
/**
 * Should awsh speak this answer itself?
 *
 * `deskUp` is the awdesk bridge answering on :47931. The desk has a body, a voice and
 * lip-sync; awsh has a terminal. When both are present the desk wins, and awsh staying
 * quiet is the feature, not a degradation. `/voice` remains the manual override for someone
 * who wants the terminal to read along anyway.
 */
export declare function ownsMouth(deskUp: boolean, manualOverride?: boolean): boolean;
/** argv for `awvoice listen`. Pure so the flags cannot drift from the docs silently. */
export declare function listenArgs(opts?: {
    seconds?: number;
    steer?: string;
    surface?: string;
}): string[];
/**
 * Read `awvoice listen --json` output.
 *
 * A non-zero exit with a message on stderr is the INTERESTING case and the one that used to
 * read as "nothing was said": the microphone being held by the desk, or PortAudio missing,
 * both produce an empty transcript otherwise. They are surfaced as errors, while a genuinely
 * silent room returns ok with an empty string — "I heard nothing" is a true answer.
 */
export declare function parseListen(stdout: string, stderr: string, code: number): ListenResult;
export type Spawner = (cmd: string, args: string[]) => {
    stdout: string;
    stderr: string;
    status: number | null;
};
/**
 * Record once and return what was heard.
 *
 * Tries the console script first and falls back to `python -m awvoice.cli`, because an
 * application-control policy can block a pip-generated .exe while the module runs fine —
 * measured on this host for the sibling bricks, and the reason every aw* CLI carries a
 * `__main__`. A missing awvoice is reported as itself, never as silence.
 */
export declare function listenOnce(opts?: {
    seconds?: number;
    steer?: string;
    surface?: string;
}, spawner?: Spawner): ListenResult;
