/**
 * `awsh swarm <list|status|launch|steer|pause|resume|cancel|delegate|board|post|nudge|capacity>`
 *
 * Drives Genesis's live SwarmBoardEngine or the local Room-backed SwarmBoard
 * via the local awsh harness daemon (:8362 `/swarms/*`), with fail-closed auth
 * (`AITHER_HARNESS_TOKEN` / `~/.aither/harness_token`, never printing secrets).
 * Also lets the owner delegate a SwarmBoard worker slot directly to a local
 * coding harness (`claude`, `codex`, `gemini`, `aither`, `awdk`).
 */
export type SwarmAction = 'list' | 'status' | 'launch' | 'steer' | 'pause' | 'resume' | 'cancel' | 'delegate' | 'board' | 'post' | 'nudge' | 'capacity' | 'help';
export declare const SWARM_ACTIONS: readonly SwarmAction[];
export declare const SWARM_HARNESSES: readonly ["claude", "codex", "gemini", "aither", "awdk"];
export interface ParsedSwarmCommand {
    action: SwarmAction;
    positional: string[];
    flags: Record<string, string | boolean>;
    json: boolean;
}
export interface SwarmCommandDeps {
    api?: <T>(path: string, init?: RequestInit) => Promise<T>;
    hasToken?: () => boolean;
    log?: (line: string) => void;
    err?: (line: string) => void;
    cwd?: string;
}
export declare function parseSwarmArgs(argv: string[]): ParsedSwarmCommand | null;
export declare function swarmUsage(): string;
export declare class CliInputError extends Error {
    constructor(message: string);
}
export declare function formatSwarmList(data: any): string;
export declare function formatSwarmStatus(view: any): string;
export declare function formatCapacity(cap: any): string;
export declare function formatSwarmBoard(data: any): string;
export declare function runSwarmCommand(argv: string[], deps?: SwarmCommandDeps): Promise<number>;
