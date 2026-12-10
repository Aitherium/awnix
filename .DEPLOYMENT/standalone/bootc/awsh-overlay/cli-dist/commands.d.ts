/**
 * Built-in slash commands for AitherShell CLI.
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
import { locateMcpGateway } from './gateway-locate.js';
import { type FleetNoun } from './fleet-verbs.js';
export type CommandHandler = (client: GenesisClient, args: string, config: ShellConfig) => Promise<void>;
interface Command {
    description: string;
    usage?: string;
    handler: CommandHandler;
}
/** Tests: swap the locator (no network) and forget the memoised answer. */
export declare function setGatewayLocatorForTest(fn?: typeof locateMcpGateway): void;
export declare function invokeMcpTool(client: GenesisClient, tool: string, params: Record<string, any>): Promise<any>;
/** /gpu, /gaming and /fleet (non-refresh): spawn fleet_verbs.py with the owner's verb, stream it. */
export declare function runFleetVerbCommand(noun: FleetNoun, args: string): number;
/** Send `text` to the desk Command agent and wait (bounded) for its reply.
 *  Exported for the test; the wait is AWSH_DESK_COMMAND_WAIT_S seconds (default 60). */
export declare function runDeskCommand(text: string, opts?: {
    waitMs?: number;
    pollMs?: number;
    log?: (line: string) => void;
}): Promise<{
    id: string;
    reply?: string;
}>;
/**
 * Alias -> canonical command. THE one place a second spelling is declared.
 *
 * Every entry in COMMANDS is a distinct command with its own handler; a second
 * spelling of the same thing lives here instead, so /help lists the command once
 * ("/imagine (alias: /draw, /gen, /generate)") and two spellings can never drift
 * into two implementations again -- /generate and /imagine, /backup and /backups,
 * /gaming and /gpu were each a full copy before they were folded in here.
 * commands.json carries these for the offline registry and is regenerated from
 * this table (check_shell_command_roster.py --write). test/command-dedupe.test.ts
 * fails on a shared handler, an alias that shadows a command, or a doubled /help row.
 */
export declare const COMMAND_ALIASES: Readonly<Record<string, string>>;
/** The canonical name `name` resolves to (itself when it is not an alias). */
export declare function canonicalCommandName(name: string): string;
/** The aliases of a canonical command, sorted (empty when it has none). */
export declare function aliasesOf(canonical: string): string[];
export declare function getCommand(name: string): Command | undefined;
/** Canonical command names only -- aliases are in COMMAND_ALIASES. */
export declare function getCommandNames(): string[];
/** Every alias spelling (for completion), excluding any shadowed by a command. */
export declare function getCommandAliasNames(): string[];
/** The /help rows: one per canonical command, aliases folded into the name cell. */
export declare function helpRows(): Array<{
    name: string;
    aliases: string[];
    description: string;
}>;
export {};
