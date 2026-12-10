/**
 * fleet-verbs.ts -- the owner's fleet verbs from the `aither` CLI.
 *
 *   /inference on | dgx | off | status  (the inference toggle; status is PROVEN per lane)
 *   /gpu sleep | wake | status          (aliases /gaming, /game; `aither -c "gpu sleep"`)
 *   /fleet sleep | wake | critical | profile <tier> | down | status
 *
 * Owner, 2026-09-27: "all the app surfaces like awdesk and awsh/awdk need to be updated to
 * work with awnix, like GPU sleep and fleet sleep". Before this file `/gaming` stopped Docker
 * Desktop (Switch-GamingMode.ps1) and never reached the podman fleet on awnix. Now every verb
 * runs AitherOS/dev/tools/fleet_verbs.py -- the ONE implementation awdesk's Fleet window,
 * `adk gpu|fleet|inference`, awnode's MCP tools and AitherZero run -- so a verb means one
 * thing on every surface. That tool sequences the in-distro engine, awmodels postures, the
 * MicroScheduler gaming lanes and the gaming lock, and proves an inference mode with one
 * tiny completion per lane through MicroScheduler (served_by checked).
 *
 * 2026-10-15: `/fleet down` is fleet_verbs `game down` (business profile + inference dgx on a
 * host with a paying tenant); the VM-off sleep is only `/fleet sleep`, by name. gpu sleep /
 * gpu wake ARE inference dgx / on.
 *
 * A typed slash command is the consent: verbs run with --execute unless --dry-run.
 * awsh ships standalone, so the tool is found on disk (AITHEROS_ROOT, the repo this file sits
 * in, or the default checkout), never imported.
 */
import { existsSync } from 'node:fs';
type Env = Record<string, string | undefined>;
export type FleetNoun = 'gpu' | 'fleet' | 'inference';
export declare const FLEET_VERBS_REL: string;
/** Slash words -> verb. The old /gaming words keep their meaning: off/stop/pause = services
 *  OFF (gpu sleep), on/start/resume = services ON (gpu wake). */
export declare const GPU_WORDS: Readonly<Record<string, 'sleep' | 'wake' | 'status'>>;
export declare const FLEET_WORDS: Readonly<Record<string, 'sleep' | 'wake' | 'critical' | 'profile' | 'down' | 'status'>>;
/** `/inference <word>` -> mode. `dgx`/`spark`/`game` all mean the desktop GPU serves nothing. */
export declare const INFERENCE_WORDS: Readonly<Record<string, 'on' | 'dgx' | 'off' | 'status'>>;
export declare const PROFILE_TIERS: readonly ["business", "platform", "critical", "full"];
export declare class FleetVerbError extends Error {
}
/**
 * `/gpu <args>`, `/fleet <args>` or `/inference <args>` -> fleet_verbs.py argv after the
 * script path. `/gpu` alone is gpu sleep (the old `/gaming` meaning: game on); `/fleet` and
 * `/inference` alone are status. Returns null for `/fleet refresh` (the image rebuild).
 */
export declare function fleetVerbArgs(noun: FleetNoun, args: string): string[] | null;
/** Where fleet_verbs.py lives: AITHEROS_ROOT, the repo this CLI sits in, the default checkout. */
export declare function findFleetVerbsTool(env?: Env, repoRoot?: string, exists?: typeof existsSync): string | null;
/** The exact process: python <fleet_verbs.py> <args>. */
export declare function fleetVerbCommand(tool: string, args: string[], env?: Env, platform?: string): {
    file: string;
    args: string[];
};
export declare const FLEET_VERBS_HELP: string;
export {};
