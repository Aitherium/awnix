/**
 * `aither solve …` / `/solve …` — run the general reasoning loop (adk.reasoning.solve)
 * from awsh.
 *
 * A THIN shell-out to `python -m adk.cli solve …`, cloned from claude-command.ts: the
 * adk CLI owns environment and model construction (`--env`, `--tier`, `--backend`),
 * budgets, events and the exit code, and a second implementation here would drift.
 * Flags are the ones the design names for `adk solve` (awdk/docs/reasoning-loop-
 * design.md §4); anything this parser does not know is forwarded verbatim and
 * argparse is the authority on it.
 *
 * Exit codes are the child's: 0 won, 1 ran and did not win, 2 could not run. When
 * adk itself is not importable by the chosen interpreter this exits 2 with the
 * install line, never a bare traceback. Not `/arc`: that name belongs to ArcPlugin,
 * which steers the fleet's solver.
 */
import { spawn as nodeSpawn } from 'node:child_process';
export declare const SOLVE_ENVS: readonly ["toy", "arc"];
export declare const SOLVE_MISSING_EXIT = 2;
export declare const ADK_INSTALL_LINE = "pip install 'aither-adk[reason]'   (add the arc extra for --env arc)";
export interface SolveArgs {
    env: string;
    game: string;
    /** Every `--flag [value]`, in order, forwarded verbatim. */
    flags: string[];
    help: boolean;
}
/**
 * Parse `aither solve [toy|arc] [game] [--flag value …]`. Pure. The first positional is
 * the env, the second the game; `--env` / `--game` are accepted too.
 */
export declare function parseSolveArgs(argv: string[]): SolveArgs;
/** Returns an error line, or '' when the args are fine. */
export declare function validateSolveArgs(p: SolveArgs): string;
/** The exact argv handed to the interpreter. */
export declare function buildSolveArgv(p: SolveArgs): string[];
export declare function solveUsage(): string;
export interface SolveDeps {
    spawn?: typeof nodeSpawn;
    /** Returns true when `import adk` works for `py`. */
    probeAdk?: (py: string) => boolean;
    env?: NodeJS.ProcessEnv;
    log?: (line: string) => void;
}
export declare function runSolveCommand(argv: string[], deps?: SolveDeps): Promise<number>;
