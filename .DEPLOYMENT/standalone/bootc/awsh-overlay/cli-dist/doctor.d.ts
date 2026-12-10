/**
 * doctor.ts -- `awsh doctor`: can this shell work here, and does it stay on this machine?
 *
 * The verdict is PURE over injected probes (runDoctor), so each outcome is testable
 * without a network. Exit codes: 0 pass, 1 fail, 2 could not judge. A probe that
 * crashed or could not run is 'unknown' -- never a pass.
 *
 * Strict mode applies when the shell is offline or the machine ships the vendor config
 * (/usr/lib/awsh/shell.yaml, an awnix image): then every check is required, and the
 * verdict matches `awnix awsh doctor`. On an ordinary desktop the offline/local checks
 * are reported as advisory, so a cloud-using install is not called broken.
 *
 * The doctor never dials an address outside this machine: every probe url is checked
 * for loopback first, and a non-loopback one is listed in `nonloopback_urls` instead.
 */
import { type LayeredConfig } from './offline.js';
export type Verdict = 'pass' | 'fail' | 'unknown';
export interface DoctorCheck {
    id: string;
    ok: boolean | null;
    detail: string;
    required: boolean;
}
export interface DoctorReport {
    schema: 1;
    verdict: Verdict;
    offline: boolean;
    strict: boolean;
    checks: DoctorCheck[];
    nonloopback_urls: string[];
    llm_url: string | null;
    model: string | null;
    harness_bind: string | null;
}
export interface Listener {
    address: string;
    port: number;
}
export interface DoctorProbes {
    nodeVersion: string;
    env: NodeJS.ProcessEnv;
    home: string;
    loadConfig: () => LayeredConfig;
    /** GET a LOOPBACK url; status null = nothing answered. */
    getJson: (url: string) => Promise<{
        status: number | null;
        body: unknown;
    }>;
    /** TCP LISTEN sockets, or null when the table cannot be read. */
    listeners: () => Promise<Listener[] | null>;
    /** File mode bits, or null when the file does not exist. */
    fileMode: (path: string) => number | null;
    platform: NodeJS.Platform;
}
export declare const DOCTOR_EXIT: Record<Verdict, number>;
export declare const DEFAULT_LLM_URL = "http://127.0.0.1:8199/v1";
export declare const DEFAULT_HARNESS_URL = "http://127.0.0.1:8362";
/** Environment variable -> config key; the environment is the top layer. */
export declare const ENV_KEYS: [string, string][];
export declare function runDoctor(p: DoctorProbes): Promise<DoctorReport>;
/** A report for a doctor that itself crashed: could not judge, never a pass. */
export declare function crashReport(err: unknown): DoctorReport;
/** Parse /proc/net/tcp{,6} text into LISTEN sockets. Exported for tests. */
export declare function parseProcNet(text: string, v6: boolean): Listener[];
export declare function defaultProbes(env?: NodeJS.ProcessEnv): DoctorProbes;
export declare function printDoctor(rep: DoctorReport): void;
