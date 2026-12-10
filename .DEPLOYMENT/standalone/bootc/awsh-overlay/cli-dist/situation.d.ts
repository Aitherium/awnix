/**
 * situation.ts — what the agent should simply KNOW about where it was asked from.
 *
 * WHY THIS EXISTS. Asked "what time is it" at the omnibox, the agent took 19.6 s
 * and answered with a sample output reading "Tuesday, June 4, 2025" — a date it
 * invented, because nothing in the request carried a clock. The model had two
 * bad options: guess, or spend a tool round-trip on `time_now` for a fact the
 * shell already had. Both are wrong for a shell. A terminal knows the time, the
 * directory, the user, the host and the shell dialect for free; a line typed
 * into it should arrive at the agent with that state attached, the way a
 * prompt string carries it for a human.
 *
 * So every turn the shell sends carries this block as a SYSTEM addition. The
 * agent answers time/date/where-am-I questions from context — no tool, no
 * guess — and every other answer is grounded in the real cwd / shell / OS
 * instead of the internet's modal assumptions (bash, Linux, sometime in 2025).
 *
 * DESIGN RULES (each one cost something to learn):
 *  - CHEAP. No subprocess, ever. `git branch` via exec costs ~60 ms on a warm
 *    box and >1 s on a cold NTFS tree; the branch is a one-line file read of
 *    `.git/HEAD` walking up from cwd, capped at 12 levels, and it is the ONLY
 *    filesystem access here. Everything else is process/OS state already in
 *    memory. A context block that makes every turn slower is a tax on the
 *    feature it decorates.
 *  - SMALL. ~10 lines, ~400 chars. It rides on every turn, so it must not
 *    crowd the model's context or bust a prompt cache: the shell appends it
 *    AFTER the stable system prompt, never before (a timestamp at the top of
 *    the system prompt invalidates the cached prefix on every single turn).
 *  - HONEST. A field it cannot determine is OMITTED, not guessed. A wrong
 *    shell name makes a wrong correction sound authoritative (the `ls -l`
 *    lesson in detectShell); a wrong timezone makes a wrong time sound exact.
 *  - THE USER'S CLOCK. This is the time on the machine the human typed on.
 *    The agent host may be elsewhere (a remote daemon, a fleet container);
 *    it attaches its own block, labelled differently. Two clocks, two labels,
 *    so the model never confuses "where I run" with "where you are".
 *
 * Kill switch: AWSH_SITUATION=0 (mirrors AWSH_OMNIBOX=0). Tested in
 * test/situation.test.ts; selfTest() here pins the properties a refactor
 * could drop silently.
 */
/** Everything the block is built from, so tests can pin it without a clock. */
export interface SituationInputs {
    now: Date;
    cwd: string;
    shellName: string;
    env: NodeJS.ProcessEnv;
    platform: string;
    release: string;
    hostname: string;
    username: string;
    gitBranch?: string;
}
/** Header line the model (and tests) recognise the block by. */
export declare const SITUATION_HEADER = "[USER'S SHELL \u2014 live state at the moment this line was sent]";
/** Read the git branch with ONE file read per level and no subprocess. */
export declare function readGitBranch(startDir: string, maxLevels?: number): string | undefined;
/** Human-readable local time: "Sunday 2026-08-23 06:11:05 (UTC-07:00, America/Los_Angeles)". */
export declare function formatLocalTime(now: Date, tz?: string): string;
/** Collect the inputs from the live process. Cheap by construction — see header. */
export declare function collectSituation(shellName: string, env?: NodeJS.ProcessEnv): SituationInputs;
/** Render the block. Pure: same inputs → same text. */
export declare function renderSituation(s: SituationInputs): string;
/**
 * Which shell dialect is the human typing in? Env-first, same ladder as
 * main.ts's detectShell() (which cannot be imported here without pulling
 * main()'s top-level side effects into the client). Unknown is SAID as
 * undefined and then OMITTED from the block — never guessed.
 */
export declare function sniffShellName(env?: NodeJS.ProcessEnv): string | undefined;
/**
 * Answer a pure state question FROM THE SHELL, deterministically, before the
 * agent is even asked.
 *
 * WHY. With the situation block attached, the model answered "what time is it"
 * correctly on one run and, minutes later, printed only `Get-Date -DisplayHint
 * DateTime` for "WHAT TIME IS IT" — and echoed the line back on the owner's
 * run. A fact the shell already holds must not depend on a small model's
 * mood. So the fact is printed by the shell in 0 ms, and the agent is asked
 * only for the part it is good at: the command that prints it.
 *
 * Deliberately NARROW: only lines that are unambiguously about the clock, the
 * directory, the user or the host. Anything else goes to the agent untouched;
 * a false positive here would hide a real question behind a timestamp.
 */
export interface StateAnswer {
    /** The value itself, from the shell's own registers. */
    value: string;
    /** The idiomatic built-in that prints it in THIS shell — also deterministic:
     *  measured 2026-08-23, the 4B orchestrator bolted a junk `-Format` string
     *  onto `Get-Date` on 5 of 6 runs however it was asked. */
    command: string;
}
export declare function answerFromSituation(line: string, s: SituationInputs): StateAnswer | undefined;
/**
 * Strip the opener a small model keeps producing at the omnibox no matter what
 * the prompt says — "This was a question, not a command." / "The line "x" is
 * not a recognized command." — measured on 1 in 2 runs of the 4B orchestrator
 * AFTER the prompt told it never to. The user typed the line; they know it is
 * not a command. Only a LEADING sentence of that shape is removed, and only
 * when something remains after it; a whole answer is never deleted.
 */
export declare function stripOmniboxOpener(answer: string): string;
/** Kill switch, mirroring AWSH_OMNIBOX. */
export declare function situationEnabled(env?: NodeJS.ProcessEnv): boolean;
/** One call for the hot path: the block, or undefined when disabled. */
export declare function buildSituation(shellName?: string, env?: NodeJS.ProcessEnv): string | undefined;
/** `--self-test`: the properties a refactor would drop silently. */
export declare function selfTest(): string[];
