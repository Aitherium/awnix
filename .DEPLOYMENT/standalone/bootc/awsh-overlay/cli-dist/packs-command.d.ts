/**
 * `/packs` and `/skills <verb>` — add-on discovery and install, delegated to `adk`.
 *
 * A THIN shell-out to `python -m adk.cli pack|skills …` (same pattern as
 * awconnect-command.ts). awdk's resolver (adk.addons) owns resolution across
 * awpack, Library packs, awnode extensions and awskills, the brick calls, the
 * approval rules and the one lock record; a second implementation here would
 * drift from the one `adk`, the agent `install_pack` tool and the desk call.
 *
 *   /packs search <query>      every source, one table
 *   /packs install <id> [--allow-community]
 *   /packs enable <id>         install if missing, then turn it on
 *   /packs update [id]         every installed add-on, or one
 *   /packs remove <id>
 *   /packs info <id>
 *   /skills search|install|update|remove <name> [--target claude|project|adk]
 *
 * Exit codes ride on the return value: adk's own status, 2 for a refused verb,
 * 3 when awdk is not installed (the answer is the install line, never a trace).
 */
export declare const PACK_VERBS: readonly ["search", "install", "enable", "disable", "update", "remove", "info", "list"];
/** UX law 4: a visible list shows five, then `+N more`. */
export declare const EXPLORE_CAP = 5;
export declare const SKILL_VERBS: readonly ["search", "install", "update", "remove", "list"];
export declare const AWDK_INSTALL_HINT: string;
export interface PacksDeps {
    env?: NodeJS.ProcessEnv;
    log?: (line: string) => void;
    /** Run python with argv, stdio inherited. Exit status, or null = could not start. */
    runPython?: (argv: string[]) => number | null;
    /** Run python with argv, stdout captured. */
    capturePython?: (argv: string[]) => {
        status: number | null;
        stdout: string;
        stderr: string;
    };
    /** Can python import adk's add-on resolver? */
    adkReady?: () => boolean;
}
/** The exact argv for `python`, or null for a verb adk does not have. */
export declare function buildPacksArgv(noun: 'pack' | 'skills', args: string[]): string[] | null;
export declare function packsUsage(): string;
export declare function runPacksCommand(noun: 'pack' | 'skills', args: string[], deps?: PacksDeps): number;
/**
 * /explore with no catalog: ask the installed adk (`adk pack search --json`), which
 * reads Genesis, the catalog bundled with awdk, the awpack shelf and awnode ext.
 * Returns the exit code: 0 with results, 1 with the reason when nothing answers.
 */
export declare function exploreViaAdk(query: string, deps?: PacksDeps): number;
export declare const CATALOGUE_VERBS: readonly ["find", "add", "remove"];
export type CatalogueVerb = typeof CATALOGUE_VERBS[number];
/**
 * The exact argv for `python`: `-m adk.cli catalog find|add|remove …`.
 * awdk (adk.catalog_person) owns the rows, the five-row cap, the steps and the undo
 * record, so this door, the desk, the web and the MCP tool give the same answer.
 * null = `add`/`remove` with no id (refused here, never forwarded).
 */
export declare function buildCatalogueArgv(verb: CatalogueVerb, args: string[]): string[] | null;
export declare function catalogueUsage(): string;
export declare function runCatalogueCommand(verb: CatalogueVerb, args: string[], deps?: PacksDeps): number;
/** Split a slash-command tail on whitespace, keeping "double quoted" words whole. */
export declare function splitArgs(args: string): string[];
