/**
 * CommandRegistry — Score-based command matching and dynamic loading.
 *
 * Loads commands from:
 *   1. commands.json (static definitions — immediate, offline fallback)
 *   2. Genesis /shell/commands (aggregated catalog — all sources)
 *   3. Genesis /shell/commands/mcp (MCP tools as callable commands)
 *   4. Built-in handlers from commands.ts
 *
 * At REPL startup, loadDynamicCommands() fetches from Genesis and merges
 * new commands into the registry. Static commands.json is never manually
 * edited again — it serves as an offline fallback only.
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
export interface CommandEntry {
    name: string;
    category: string;
    description: string;
    aliases: string[];
    subcommands: string[];
    source: string;
    handler?: (client: GenesisClient, args: string, config: ShellConfig) => Promise<void>;
    genesisEndpoint?: string;
}
interface DynamicCommandEntry {
    name: string;
    category: string;
    description: string;
    aliases: string[];
    subcommands?: string[];
    source: string;
    genesis_endpoint?: string;
    params?: any[];
}
export declare class CommandRegistry {
    private commands;
    private aliasMap;
    private dynamicLoaded;
    /** MCP tools discovered from Genesis — callable via /tools/call. */
    private mcpTools;
    constructor();
    private loadFromJSON;
    /**
     * Fetch the unified command catalog from Genesis /shell/commands.
     * Merges discovered commands into the registry without overwriting
     * existing handlers. Call once at REPL startup.
     */
    loadDynamicCommands(client: GenesisClient, config?: ShellConfig): Promise<number>;
    /** Get all discovered MCP tools. */
    getMcpTools(): DynamicCommandEntry[];
    /** Check if an MCP tool exists by name. */
    getMcpTool(name: string): DynamicCommandEntry | undefined;
    /** Register a built-in handler for a command. */
    registerHandler(name: string, handler: CommandEntry['handler']): void;
    /** Resolve a command name (handles aliases). */
    resolve(input: string): CommandEntry | undefined;
    /** Get all command names (including aliases). */
    allNames(): string[];
    /** Get all commands. */
    allCommands(): CommandEntry[];
    /** Whether dynamic commands have been loaded from Genesis. */
    isDynamicLoaded(): boolean;
    /** Score-based fuzzy matching for tab completion. */
    match(partial: string, limit?: number): string[];
    /** Get commands by category. */
    byCategory(): Map<string, CommandEntry[]>;
    get size(): number;
}
export declare function getCommandRegistry(): CommandRegistry;
export {};
