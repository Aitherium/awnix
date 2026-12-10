/**
 * Automatic Crash & Error Reporter for AitherShell.
 *
 * Catches uncaught exceptions and unhandled rejections, prompts the user
 * to submit an error report, and creates a GitHub issue via Genesis API.
 *
 * Flow:
 *   1. Error caught → format crash report
 *   2. Prompt user: "Send error report? (Y/n)"
 *   3. POST to Genesis /feedback → Genesis creates GitHub issue
 *   4. Show issue URL or fallback support link
 */
/** Set the current command context for crash reports. */
export declare function setCurrentCommand(cmd: string): void;
/** Mark the TUI active (pass its destroy fn) or inactive (pass null). */
export declare function setTuiActive(teardown: (() => void) | null): void;
/** Offline, a crash report is never sent: not to Genesis, not via `gh issue create`, and
 *  not on the non-TTY auto-consent path. Exported for the test. */
export declare function crashReportAllowed(env?: NodeJS.ProcessEnv, opts?: {
    home?: string;
    root?: string;
}): boolean;
export declare function installCrashReporter(): void;
/**
 * Wrap an async function with crash reporting.
 * On error, prompts to send report before re-throwing.
 */
export declare function withCrashReporting<T>(fn: () => Promise<T>, command?: string): Promise<T>;
