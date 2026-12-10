/**
 * cli-args.ts — argv classification for the `aither` front door.
 *
 * Extracted from main.ts so it can be tested without booting the CLI.
 *
 * The defect this exists to prevent: `collectPositional` used to be a loop that
 * `break`s on the first argument starting with '-'. Every documented flag+message
 * form therefore collected ZERO positionals —
 *
 *     aither -e 1 "Reply with exactly: PONG"      → interactive REPL, not an answer
 *     aither --will iris "draft the post"          → interactive REPL
 *     aither -s casual -a demiurge "review this"   → interactive REPL
 *
 * — and the failure is a SILENCE: no error, no usage message, exit code 0 once the
 * user quits. In a script or a CI step it reads as a hang, and the flags were
 * already being parsed correctly a few lines earlier, so every "is the flag
 * handled?" check passed. Same class as the python adk-shell front door, where
 * `aither "question"` died with `No such command`.
 */
/**
 * Collect the one-shot message from argv, skipping flags and their values.
 *
 * Returns an empty array when there is no message (→ interactive REPL), which is
 * the ONLY case that should open the REPL.
 */
export declare function collectPositional(args: string[]): string[];
