/**
 * `aither claude <task…>` / `/claude <task…>` — hand a scoped task to a Claude Code
 * subagent through the adk runner daemon.
 *
 * This is the awsh → Claude Code direction of the handoff (the other direction is
 * the `/aither` slash command in `.claude/commands/aither.md`). It is deliberately a
 * THIN shell-out to `python -m adk.cli claude spawn`: the runner owns scope, budget,
 * account selection and the fail-closed Bearer auth, and duplicating any of that
 * here would be a second implementation that drifts. The flag names below are the
 * runner's OWN (`adk claude spawn --help`, read 2026-09-02) — `--allow`,
 * `--budget-usd`, `--timeout`, `--goal`. Nothing is invented; the only mapping is
 * the shorter `--budget` → `--budget-usd`.
 *
 * Auth: the runner resolves its token as explicit `--token` →
 * AITHER_CLAUDE_RUNNER_TOKEN → AITHER_INTERNAL_SECRET → the persisted token file
 * under ~/.aither/claude-runner. So an unset AITHER_INTERNAL_SECRET is not fatal
 * here — the spawn may still authenticate through the persisted file — but it IS
 * the usual reason a spawn 401s, and that 401 names nothing. Hence the one-line
 * hint below instead of a silent fall-through.
 */
export declare const DEFAULT_ALLOW = "Read";
export declare const DEFAULT_BUDGET_USD = "0.25";
export declare const DEFAULT_TIMEOUT_SEC = "300";
export interface ClaudeArgs {
    /** The task prompt, joined from every positional token. */
    task: string;
    allow: string;
    budget: string;
    timeout: string;
    goal: string;
    /** Any other `--flag [value]` pairs, forwarded verbatim (argparse validates them). */
    passthrough: string[];
    help: boolean;
}
/**
 * Parse `aither claude …` argv. Pure — no I/O — so it is testable, the same way
 * parseStorageArgs is. Flag rule: `--name value` when the next token is not
 * itself a flag, else a boolean switch. Positional tokens form the task.
 */
export declare function parseClaudeArgs(argv: string[]): ClaudeArgs;
/** Build the exact argv handed to `python -m adk.cli claude spawn …`. */
export declare function buildSpawnArgv(p: ClaudeArgs): string[];
/** Validate the numeric flags before anything is spawned; returns an error line or ''. */
export declare function validateClaudeArgs(p: ClaudeArgs): string;
/**
 * The one-line credential hint. Printed to stderr when AITHER_INTERNAL_SECRET is
 * unset so a later 401 from the runner has a named cause. Never the value itself.
 */
export declare function internalSecretHint(env?: NodeJS.ProcessEnv): string;
/** Python launcher: AITHER_PYTHON wins, else `python` on Windows, `python3` elsewhere. */
export declare function pythonExecutable(env?: NodeJS.ProcessEnv): string;
export declare function claudeUsage(): string;
export interface ClaudeCommandOptions {
    /** True when invoked from inside the awsh REPL (`/claude`), where this process's
     *  stdin belongs to readline and a pty attach would fight it. */
    fromRepl?: boolean;
}
/**
 * `aither claude` with NO task: Claude Code itself, in this terminal, as a session the
 * daemon owns. Two things differ from typing `claude`: the session is steerable NOW (a
 * voice line from the desk or `/tell` lands in its input box immediately, because the
 * daemon holds the keyboard), and it outlives this terminal (Ctrl+] detaches;
 * `aither harness attach --pty <id>` returns). The brain stays whatever Claude Code is
 * configured with -- the daemon scrubs its own model wiring from the child.
 */
export declare function openClaudeHere(opts?: ClaudeCommandOptions): Promise<number>;
export declare function runClaudeCommand(argv: string[], opts?: ClaudeCommandOptions): Promise<number>;
