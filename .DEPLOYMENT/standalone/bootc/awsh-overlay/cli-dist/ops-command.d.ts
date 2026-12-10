/**
 * `aither ops …` / `/ops …` / `/backups …` — the platform control plane from the CLI.
 *
 * One Genesis API (`/platform/ops/v1`, AitherOS/config/platform_ops.yaml) behind
 * every surface. The verb list is NOT hard-coded: it comes from GET /catalog, so a
 * new op in the registry is a new CLI verb with no CLI release.
 *
 *   aither ops                                   list nouns and verbs (the catalog)
 *   aither ops <noun> state                      read, executed inline, with its proof
 *   aither ops <noun> <verb> [k=v…]              DRY RUN (default): the plan, nothing changes
 *   aither ops <noun> <verb> [k=v…] --apply      start the run (guarded ops wait for a card)
 *            [--agent genesis]                   hand it to an agent (parent + child run)
 *            [--watch]                           follow it to a terminal state
 *   aither ops runs [noun]                       recent runs
 *   aither ops show <run_id>                     one run, with proof checks
 *   aither ops approve|reject <run_id>           a HUMAN answers the approval card
 *   aither ops cancel <run_id>
 *
 * Every call goes through GenesisClient.requestDetailed, which preserves the
 * server's error (401/403/409/422) instead of collapsing it to "no data".
 */
import type { GenesisClient } from './client.js';
export interface OpsArgs {
    noun: string;
    verb: string;
    params: Record<string, string>;
    positional: string[];
    apply: boolean;
    watch: boolean;
    json: boolean;
    agent: string;
    help: boolean;
}
/** Pure argv parser (shared with test/ops-args.test.ts). `k=v` tokens are params. */
export declare function parseOpsArgs(argv: string[]): OpsArgs;
export declare function renderRun(run: any): string;
/**
 * Entry point for `aither ops …` (main.ts), `/ops …` and `/backups …` (commands.ts).
 * 0 ok · 1 the request or the run failed · 2 usage — never 0 on silence.
 */
export declare function runOpsCommand(argv: string[], client: GenesisClient): Promise<number>;
