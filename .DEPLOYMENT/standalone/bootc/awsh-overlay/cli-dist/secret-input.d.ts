/**
 * Reading a secret without printing it, and keeping it out of history.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * Reported live 2026-08-22, setting a GobboNet app password from awsh:
 *
 *     / /password
 *     /password <new-password>   at least 4 characters
 *
 * The help does not merely ALLOW the password on the command line, it
 * INSTRUCTS it. Follow that instruction and the secret is echoed to the
 * terminal, left in scrollback, and -- the part nobody sees --
 * `saveHistory(config.historyFile, input)` runs at the top of `processLine`,
 * so it is APPENDED TO A FILE ON DISK in plaintext, where it stays after the
 * terminal is closed and gets re-read into the next session's history.
 *
 * Both halves live here on purpose. There were already two `saveHistory`
 * implementations (`repl.ts` and `tui/repl-tui.ts`) and one hidden-input
 * reader hidden inside a closure in `commands.ts`, reachable by nothing else.
 * A redaction rule applied to one lane and not the other is not a fix; it is a
 * leak that now looks handled. Same for a second, subtly different, copy of a
 * raw-mode reader.
 */
/**
 * Prompt for a secret with the characters suppressed.
 *
 * Extracted verbatim from the `/login` path in `commands.ts`, which had the
 * only correct implementation in the tree and kept it as a local closure.
 *
 * Returns '' on Ctrl+C, which every caller must treat as "cancelled" rather
 * than as an empty password -- an empty string that reached a hashing routine
 * would set a password of nothing and report success.
 */
export declare function askHidden(prompt: string): Promise<string>;
/**
 * Does this input line carry a secret that must never be written to history?
 *
 * TRUE only when an argument is actually present: a bare `/password` is the
 * safe interactive form and is worth keeping in history, because a user
 * pressing Up to re-run it is exactly the behaviour we want to encourage.
 */
export declare function isSecretBearing(line: string): boolean;
/**
 * What to write to the history file instead.
 *
 * The command is KEPT and only the value is dropped, so the history still
 * shows what the user did. Replacing the whole line with nothing makes a
 * session's history silently disagree with what happened, which is its own
 * small lie.
 */
export declare function redactForHistory(line: string): string;
