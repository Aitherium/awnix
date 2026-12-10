/**
 * Claude Code hooks, seen from the awsh agent REPL.
 *
 * Measured 2026-11-09 on a harness `claude` session: hooks DO run (ten SessionStart
 * hooks, every one `hook_started` then `hook_response` outcome=success), but the
 * harness forwards them as `notice` events with text `system/hook_*`, and the REPL
 * printed nothing -- so a Stop hook that BLOCKED a turn, or a PreToolUse hook that
 * refused a tool, was invisible. Here a failure prints the moment it arrives (name,
 * exit code, first line of what it said); successes fold into one dim line per turn;
 * `/hooks` shows everything the session has run.
 */
export interface HookOutcome {
    /** SessionStart, PreToolUse, Stop, ... */
    event: string;
    /** e.g. `SessionStart:startup`, `PreToolUse:Bash` */
    name: string;
    ok: boolean;
    exitCode: number;
    outcome: string;
    /** First non-empty line of stderr, else stdout/output, capped. '' on success. */
    detail: string;
}
/** Pure: the hook outcome carried by a harness event, or null when it is not one. */
export declare function hookOutcome(ev: any): HookOutcome | null;
/** Pure: the loud line for a failed or blocking hook. Exit 2 is Claude Code's "block". */
export declare function formatHookFailure(o: HookOutcome): string;
/** Counts per hook event, in first-seen order. */
export declare class HookTally {
    private counts;
    readonly failures: HookOutcome[];
    add(o: HookOutcome): void;
    get size(): number;
    /** `hooks: SessionStart 10 ok · Stop 1 ok, 1 failed` ('' when nothing ran). */
    summary(): string;
}
