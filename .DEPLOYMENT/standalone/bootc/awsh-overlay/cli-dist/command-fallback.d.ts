/**
 * command-fallback.ts — make catalog-only commands executable, in BOTH REPLs.
 *
 * A slash command that has no built-in handler in COMMANDS can still be real:
 *   - an MCP tool the registry discovered (/shell/commands/mcp, remote MCP), or
 *   - a Genesis route tagged @shell_command, which /shell/commands returns with
 *     `genesis_endpoint` (e.g. /shell/ctl/temp, /ctl/verbs).
 * Before this module those entries showed in the picker and then printed
 * "Unknown command" — the registry stored `genesisEndpoint` and nothing read it,
 * and the TUI had no fallback at all. One resolver + one runner, shared by
 * repl.ts and tui/repl-tui.ts, so the two can no longer drift.
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
import type { CommandRegistry } from './command-registry.js';
export type CommandFallback = {
    kind: 'mcp';
    name: string;
    tool: string;
} | {
    kind: 'genesis';
    name: string;
    endpoint: string;
};
/** Parse slash-command args as JSON params or `key=value` pairs (bare words → `input`). */
export declare function parseToolParams(args: string): Record<string, any>;
/** How a command with no built-in handler can still run, or null when it cannot. */
export declare function resolveFallback(registry: CommandRegistry, name: string): CommandFallback | null;
export interface FallbackResult {
    ok: boolean;
    /** Short label for the output header, e.g. "MCP: foo" or "Genesis: /shell/ctl/temp". */
    label: string;
    output?: any;
    error?: string;
}
/** Execute a resolved fallback. Never throws; errors come back in `error`. */
export declare function runFallback(client: GenesisClient, fb: CommandFallback, args: string, config: Pick<ShellConfig, 'sessionId'>): Promise<FallbackResult>;
/** Render a fallback's output as text: a `message` field wins, else JSON. */
export declare function formatFallbackOutput(output: any): string;
