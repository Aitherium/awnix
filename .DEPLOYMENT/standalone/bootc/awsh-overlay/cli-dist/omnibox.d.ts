/**
 * omnibox.ts — the line you type is a QUESTION, not necessarily a command.
 *
 * WHY THIS EXISTS. A shell has exactly one response to a line it does not
 * recognise: `command not found`. So the moment you want to look something up you
 * leave the terminal for a browser and lose the directory, the environment and the
 * session you were already in — when everything needed to answer you was right
 * there. This module makes an unrecognised line reach an agent instead.
 *
 * ── THE MEASUREMENT THAT SHAPES THE WHOLE DESIGN ─────────────────────────────
 * PowerShell runs MODULE AUTO-DISCOVERY *before* it raises CommandNotFoundAction:
 * on a miss it scans every directory on $env:PSModulePath looking for a module
 * that exports that name. The handler installed here therefore cannot be faster
 * than that scan, however it is written.
 *
 * Measured 2026-08-20, `pwsh -NoProfile`, same missing command, same box:
 *
 *     PSModulePath includes a repo ROOT (100 dirs) :  > 60,000 ms  (timed out)
 *     PSModulePath without it                      :        81 ms
 *
 * A ~750x penalty on EVERY typo, and it is invisible: nothing errors, nothing
 * logs, the command eventually fails exactly as expected — it just takes a minute
 * to say so. So `judgeOmnibox()` is not a nicety bolted on the side: an omnibox
 * installed over a pathological PSModulePath is a terminal that hangs for a minute
 * before answering, which is strictly WORSE than `command not found`.
 *
 * So the emitted snippet WARNS at install time, naming the offending entry, and
 * `awsh doctor` measures a real miss and judges it against MISS_BUDGET_MS. The
 * install-time check is STRUCTURAL (counting directories, ~40 ms) rather than
 * timed, because measuring a miss would cost the very 60 s being warned about --
 * on every single shell start.
 *
 * This docstring previously claimed `init` REFUSED to install in that state. It
 * did not: judgeOmnibox() was reachable only from the test suite, so 23 green
 * tests covered a feature production never ran. That is the same silent-no-op
 * this module's own guards exist to prevent, and it is why the claim now
 * describes a code path you can follow.
 *
 * ── THE GUARD THAT WAS WRONG, AND THE MEASUREMENT THAT REPLACED IT ───────────
 * CommandNotFoundAction is a blunt instrument: it also fires for
 * `Get-Command foo -ErrorAction SilentlyContinue`, which is how every script tests
 * whether a tool is installed. There can be hundreds per profile load, and
 * answering them would fire an agent request per probe — invisibly, and billed.
 *
 * The obvious guard is a call-stack depth check, and it DOES NOT WORK. Measured:
 *
 *     lookup                                  CommandOrigin   depth
 *     Get-Command foo -EA SilentlyContinue    Runspace          2
 *     foo              (typed at top level)   Runspace          2
 *     foo              (inside a scriptblock) Internal          3
 *     foo              (inside a function)    Internal          3
 *
 * Depth is 2 for BOTH the probe and the real invocation, so a depth rule lets
 * everything through while looking like a filter — a hole that would have shipped
 * silently. `CommandOrigin` is the real discriminator: `Internal` covers every
 * lookup made from inside a function, script, module or profile, which is where
 * essentially all tool probes live. What remains is a human literally typing
 * `Get-Command foo` at the prompt, which is rare and cheap.
 */
export type InitShell = 'pwsh' | 'powershell' | 'bash' | 'zsh';
/** Shells we can emit an integration for, in the spelling `init` accepts. */
export declare const INIT_SHELLS: readonly InitShell[];
/**
 * Slowest acceptable command-miss resolution before the omnibox is worth having.
 *
 * 81 ms is the healthy figure measured above; 1500 ms is generous headroom for a
 * cold filesystem cache and a slower disk. Past this a human reads the terminal as
 * hung, and the omnibox gets blamed for a stall that predates it.
 */
export declare const MISS_BUDGET_MS = 1500;
/**
 * The model a practical decision is routed to, and the one used when the caller
 * cannot reach it. Both are LOCAL: aither-deliberate is Bonsai-2 27B on the 5090
 * through the spine (measured 2026-10-04 on held-out practical questions: 5/6 and
 * 8/10), the reasoning lane is DeepSeek-V4 served on the DGX pool. Until 2026-11-12
 * this was aither-deepseek, the paid DeepSeek API, which now answers 402 Payment
 * Required: every decision question failed over to the pool after a wasted round trip.
 */
export declare const DELIBERATE_MODEL = "aither-deliberate";
export declare const DELIBERATE_FALLBACK = "aither-reasoning";
/** The spine's /llm/queue/detail, as far as the progress line reads it. */
export interface SpineQueueDetail {
    queued?: Array<{
        source?: string | null;
        model?: string | null;
        age_s?: number | null;
    }>;
    inflight?: Array<{
        source?: string | null;
        model?: string | null;
        lane?: string | null;
        age_s?: number | null;
        done?: boolean;
    }>;
}
/**
 * One line saying where THIS shell's turn is on the spine, or null when there is
 * nothing worth saying. "Mine" = the shell's source (desk:awsh) or its model.
 *
 *   queued on llamacpp_local (2 of 3)    -- waiting; 2nd oldest of 3 queued
 *   running on llamacpp_local (3 in flight)
 *   spine busy (4 queued, 3 running)     -- cannot tell which request is ours
 *
 * Why: a turn queued behind a full Bonsai lane sat silent for up to 120 s and then
 * expired (2026-11-11, 'lane llamacpp_local is full (3 of 3)'); the person could not
 * tell a slow model from a stuck queue. Pure, so the test pins the wording.
 */
export declare function formatLaneProgress(detail: SpineQueueDetail | null | undefined, mine: {
    source?: string;
    model?: string;
}): string | null;
/**
 * The omnibox framing for a decision. The shell framing ("typed at a shell prompt
 * where a command was expected") made the model role-play a shell -- measured
 * replies opening "bash: should: command not found". The constraint sentence is
 * the one that took the pool from 7/12 to 11/12; it carries no worked example,
 * because one ("walking leaves the car at home") was parroted into the bike
 * answer as "riding your bike leaves it at home".
 */
export declare const DECISION_FRAMING: string;
/**
 * Is this line a practical DECISION worth a slower, reasoned answer?
 *
 * "should I drive or walk to the car wash?" needs the model to notice what has
 * to physically be where; the fast orchestrator never did (0/6, measured
 * 2026-10-03), the reasoning model with thinking did. Narrow on purpose: only
 * "should/can/could/would I ...", "how can/do/would I ...", "is it better ..."
 * and "X or Y?" questions pay the 7-60 s wait. Lookups, typos and chat stay fast.
 */
export declare function isDeliberateQuestion(line: string): boolean;
/**
 * Image files a typed line names, in order, deduplicated -- only ones that exist.
 *
 * Until 2026-10-04 an omnibox line could not carry an image at all: "what is in
 * C:\shots\error.png" sent the PATH as text and the model guessed. A token counts
 * when it ends in an image extension and `exists` says the file is there; quotes
 * around it are stripped, so a quoted path with spaces works too.
 */
export declare function findImagePaths(line: string, exists: (p: string) => boolean): string[];
/**
 * Does the line ask about the image on the clipboard? A terminal cannot paste an
 * image, so "what's in this screenshot" after Win+Shift+S means the clipboard.
 */
export declare function wantsClipboardImage(line: string): boolean;
/** Emit the shell integration for `awsh init <shell>`. */
export declare function omniboxInitScript(shell: InitShell): string;
export interface OmniboxVerdict {
    ok: boolean;
    missMs: number;
    /** PSModulePath entries that look like a source tree rather than a module dir. */
    offenders: string[];
    reason: string;
    remedy?: string;
}
/**
 * A PSModulePath entry is legitimate when it CONTAINS module directories. A repo
 * root contains a hundred directories that are not modules, and PowerShell stats
 * its way through every one of them on every miss.
 *
 * Deliberately conservative: flagged only when BOTH large and manifest-poor. A big
 * legitimate module directory (the Windows one holds ~90) must never be flagged —
 * a check that cries wolf gets ignored, which is how the real offender keeps its
 * cover.
 */
export declare function classifyModulePath(entry: string, dirCount: number, manifestCount: number): boolean;
export declare function judgeOmnibox(missMs: number, offenders: string[]): OmniboxVerdict;
/** `--self-test` — every claim above, driven by numbers instead of a subprocess. */
export declare function selfTest(): string[];
/**
 * The Windows Terminal install payload.
 *
 * WHY THIS IS A FUNCTION WITH A TEST INSTEAD OF A LINE IN A RUNBOOK.
 * The obvious install -- appending to the PowerShell profile -- is IMPOSSIBLE on
 * a machine with Controlled Folder Access enabled: ~/Documents is unwritable,
 * and the refusal presents as "Could not find file" on a CREATE while
 * Add-Content reports success. So the fallback is the terminal profile's own
 * command line, and that string is parsed TWICE -- once as JSON, then split
 * into argv by Windows before pwsh ever sees it.
 *
 * The first version used escaped double quotes. That is valid JSON and it
 * SURVIVED validation, then arrived at the parser unquoted and every new tab
 * opened with
 *     ParserError: You must provide a value expression following the '/' operator
 * -- i.e. the check that passed was checking the wrong layer. So the payload
 * contains NO double quotes and NO backslashes at all: single quotes need no
 * JSON escaping and survive the argv split intact.
 */
export declare function terminalCommandlineSuffix(): string;
/** Is this commandline already carrying the omnibox install? */
export declare function terminalCommandlineHasOmnibox(commandline: string): boolean;
/**
 * Append the install to an existing Windows Terminal commandline, idempotently.
 * Returns the unchanged input when it is already installed.
 */
export declare function withTerminalOmnibox(commandline: string): string;
