/**
 * `aither well` — draw the ambient context: what branch, what changed, who holds files.
 *
 * The well is a background-refreshed snapshot computed continuously by the daemon.
 * Instead of shelling out to git, listing active leases, and guessing at fleet state on
 * every turn, the daemon maintains a single source of truth and serves it instantly.
 */
export declare function runWellCommand(args: string[]): Promise<number>;
