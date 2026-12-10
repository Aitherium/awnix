export declare const DEFAULT_FLEET_DISTRO = "awnix";
export declare const FLEET_ATTACH_TASK = "AitherOS-AttachFleetData";
type Env = Record<string, string | undefined>;
/** nodes.<awnix>.fleet_distro from a nodes.yaml text, or null. Same line scan as the Python resolver. */
export declare function readNodesFleetDistro(text: string): string | null;
/** The fleet distro name: env chain, then nodes.yaml, then "awnix". */
export declare function resolveFleetDistro(env?: Env): string;
/** argv that asks the fleet host whether systemd is up. */
export declare function fleetProbeArgv(env?: Env): string[];
/** The recovery as labelled argv steps. Pure: never a global shutdown, never a VM kill. */
export declare function fleetRecoverPlan(env?: Env): Array<[string, string[]]>;
/** The last line of `systemctl is-system-running` output (NULs stripped), or 'unreachable'. */
export declare function parseFleetState(raw: string | null | undefined): string;
/** True for a fleet host that must be left alone (up, or mid-boot). */
export declare function fleetStateIsUp(state: string): boolean;
export {};
