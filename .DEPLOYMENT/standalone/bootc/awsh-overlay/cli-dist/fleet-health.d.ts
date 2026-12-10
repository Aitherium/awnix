/**
 * Fleet health from the container runtime that actually runs the fleet.
 *
 * WHY THIS EXISTS (measured 2026-11-09, awsh 1.18.10 as root in the awnix distro):
 * the banner said `10 down` while `podman ps -a` listed 54 containers and NONE
 * unhealthy. The banner only ever asked `docker`, and awnix has no docker -- the
 * fleet is rootful podman. `docker` failing made discovery return null, null fell
 * back to probing eleven static 127.0.0.1 ports, and every container that does not
 * publish on the distro loopback (most of them, by design) read as DOWN.
 *
 * So: ask docker, then podman, and take the first runtime that answers. Count the
 * whole fleet from the same output, so the header can say `fleet 47/54 up` instead
 * of a down-count over a guessed probe set.
 */
/** Container runtimes in the order they are asked. docker first keeps every host
 *  that has one exactly as before; podman is what the awnix fleet runs. */
export declare const RUNTIMES: readonly ["docker", "podman"];
export type Runtime = typeof RUNTIMES[number];
/** The `ps` template both runtimes accept. */
export declare const PS_FORMAT = "{{.Names}}\t{{.Status}}\t{{.Ports}}";
export interface FleetHealth {
    runtime: Runtime;
    /** Every container the runtime knows, including never-started `Created` ones. */
    total: number;
    running: number;
    healthy: number;
    unhealthy: number;
    starting: number;
    /** Exited with a NON-zero code: a crash, not a finished one-shot job. */
    failed: number;
    /** Exited 0 (finished init jobs) plus `Created` (never started). Not a fault. */
    idle: number;
    unhealthyNames: string[];
    failedNames: string[];
}
/** Classify one `Status` column. Docker says `(health: starting)`, podman `(starting)`. */
export declare function classifyStatus(status: string): 'healthy' | 'unhealthy' | 'starting' | 'running' | 'failed' | 'idle';
/** Pure: summarise `ps -a --format PS_FORMAT` output. */
export declare function summarizePs(text: string, runtime: Runtime): FleetHealth;
export type SpawnLike = (cmd: string, args: string[]) => {
    status: number | null;
    stdout?: string | null;
};
/**
 * Raw `ps -a` output from the first runtime that answers, or null when none does.
 * null ("could not ask") stays distinct from "" ("asked, nothing runs here").
 */
export declare function containerPs(spawn?: SpawnLike): {
    runtime: Runtime;
    text: string;
} | null;
/** The fleet as the runtime sees it, or null when no runtime answered. */
export declare function measureFleet(spawn?: SpawnLike): FleetHealth | null;
/** `fleet 47/49 up · 2 unhealthy` -- running over everything that is SUPPOSED to run
 *  (running + crashed); finished jobs and never-started containers are not owed. */
export declare function formatFleet(f: FleetHealth): string;
/** Names worth acting on, worst first, capped (the reader's working memory is the screen). */
export declare function fleetProblems(f: FleetHealth, max?: number): string[];
