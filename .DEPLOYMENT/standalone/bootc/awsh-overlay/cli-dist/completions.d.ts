/**
 * Tab completion for commands, @agent mentions, and !shell shortcuts.
 */
import type { GenesisClient } from './client.js';
/**
 * Refresh the completion command list from the registry.
 * Called after loadDynamicCommands() merges new commands.
 */
export declare function refreshCommandCompletions(): void;
export declare const STRATEGY_DIRECTIVES: {
    trigger: string;
    hint: string;
}[];
export declare function loadAgentNames(client: GenesisClient): Promise<string[]>;
/**
 * Resolve an @mention to a canonical agent name using the directory.
 * Returns { resolved: canonicalName } on success, { unknown: rawName } on failure.
 */
export declare function resolveAgentMention(mention: string): {
    resolved?: string;
    unknown?: string;
};
/** Get all known agent names + aliases for completions. */
export declare function getAgentCompletionNames(): string[];
export declare const SUBCOMMAND_DEFS: Record<string, [string, string][]>;
export declare const SUBCOMMANDS: Record<string, string[]>;
export declare function completer(agents: string[]): (line: string) => [string[], string];
