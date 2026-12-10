/**
 * `aither storage …` / `/storage …` — the awstorage inventory control plane
 * from the CLI.
 *
 * Reads go through GenesisClient against `/api/v1/storage/*`
 * (routers/storage.py). There is no `approve`/`apply` subcommand here on
 * purpose: the router exposes no such route (a human answers a decision
 * card through /api/decisions, never through this CLI — see
 * `.AITHEROS/AWSTORAGE-DESIGN.md` N4/SIC007). `scan --local` is the one
 * subcommand that never touches the network — it spawns the standalone
 * `awstorage` scanner CLI in-place.
 */
import type { GenesisClient } from './client.js';
import { type FileHit, type DupeGroup, type TreeChild } from './storage-client.js';
export interface StorageArgs {
    sub: string;
    flags: Record<string, string | boolean>;
    positional: string[];
    help: boolean;
}
/**
 * Minimal flag parser shared by every storage subcommand: `--name value` when
 * the next token isn't itself a flag, else `--name` is a boolean switch.
 * Everything else is positional.
 */
export declare function parseStorageArgs(argv: string[]): StorageArgs;
/** Pure: table rows for a files search page. */
export declare function fileHitRows(items: FileHit[]): string[][];
/** Pure: one row per duplicate group, largest waste first. */
export declare function dupeRows(groups: DupeGroup[]): string[][];
/** Pure: tree children, largest first. */
export declare function treeRows(children: TreeChild[]): string[][];
/**
 * Entry point for both `aither storage …` (main.ts interception) and the
 * `/storage …` REPL builtin (commands.ts, tokenized with parseQuotedArgs).
 * Returns an exit-style code: 0 ok, 1 the request failed, 2 a usage error —
 * never 0 on silence.
 */
export declare function runStorageCommand(argv: string[], client: GenesisClient): Promise<number>;
