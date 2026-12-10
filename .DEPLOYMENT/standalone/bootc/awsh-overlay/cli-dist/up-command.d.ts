export interface AdkSpawnResult {
    ran: boolean;
    code: number;
}
/** Run `adk <args>` via installed `adk` binary or python3.11/python3/python `-m adk.cli`. */
export declare function runAdkCli(adkArgs: string[]): AdkSpawnResult;
/** `awsh up [--status|--down|--dry-run|--no-daemons|--json]` */
export declare function runUpCommand(args: string[]): number;
/** `awsh antigravity [setup|doctor|sessions|spawn|steer|help]` */
export declare function runAntigravityCommand(args: string[]): Promise<number>;
