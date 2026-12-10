/**
 * interactive.ts — Generic interactive argument collection for slash commands.
 *
 * The shell's command handlers historically printed a static "Usage: ..." block
 * when invoked with missing arguments (e.g. bare `/safety`), forcing the user to
 * retype the whole line. This module turns the EXISTING `SUBCOMMAND_DEFS` arg
 * hints (completions.ts) into real @inquirer prompts so every command with a
 * subcommand table becomes fully interactive — pick a subcommand, then get
 * select/input/confirm prompts for each declared argument and flag.
 *
 * Nothing here is command-specific: it reads the arg-hint grammar already used
 * for tab completion and the `/` picker, so new commands become interactive for
 * free just by having a SUBCOMMAND_DEFS entry.
 *
 * MUST be called only while the shell has released stdin (the TUI's runDetached,
 * or the readline REPL's detach block) so @inquirer owns the keystrokes.
 *
 * Arg-hint grammar (from SUBCOMMAND_DEFS, e.g. `'<a|b|c> [--context <ctx>] [--flag]'`):
 *   <name>            required positional (text input)
 *   <a|b|c>           required positional, enum  → select menu
 *   "<name>"          required positional, wrap value in quotes on assembly
 *   [name]            optional positional
 *   --flag <val>      optional flag with a value
 *   [--flag quick|x]  optional flag, enum value → select menu
 *   [--flag]          optional boolean flag      → confirm
 *   approve|reject    bare enum positional
 *   — description     everything after an em-dash is help text, stripped
 */
export interface ArgSpec {
    name: string;
    required: boolean;
    isFlag: boolean;
    flagName?: string;
    boolean?: boolean;
    options?: string[];
    quoted?: boolean;
}
/** Parse an arg-hint spec string into an ordered list of ArgSpecs. */
export declare function parseSpec(hint: string): ArgSpec[];
/**
 * Run the full interactive flow for a command given its SUBCOMMAND_DEFS entries.
 * Returns the argument string to hand the command handler (e.g. `set unrestricted
 * --context coding`), an empty string for a no-arg subcommand, or null if cancelled.
 */
export declare function collectArgs(cmdName: string, subDefs: ReadonlyArray<readonly [string, string]>): Promise<string | null>;
