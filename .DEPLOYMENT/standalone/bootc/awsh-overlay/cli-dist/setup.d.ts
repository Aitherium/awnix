/**
 * `awsh setup` -- make the shell actually work on this machine, and PROVE it.
 *
 * Every failure this exists for was SILENT. Measured 2026-08-21 on a real
 * install, in the order a user hits them:
 *
 *   1. The shim was placed in a directory that was on `$env:PATH` in the
 *      installing process and in NEITHER persisted PATH. `awsh` did not resolve
 *      in a new terminal, and the omnibox hook -- whose guard is
 *      `Get-Command awsh ... -ErrorAction SilentlyContinue` -- fell back to the
 *      ordinary "not recognized" error. Indistinguishable from not installed.
 *   2. Controlled Folder Access made ~/Documents unwritable, so writing the
 *      PowerShell profile REPORTED SUCCESS and changed nothing. Two installs
 *      were confirmed done before anyone read the file back.
 *   3. The configured endpoint served an HTML page on /v1, so the shell showed
 *      "(no response)" with no reason.
 *   4. Pack discovery followed a stale env pointer at another drive, so real
 *      packs were invisible and typing one got a guess from the agent.
 *
 * The rule this module is built on: **every step verifies by observing the
 * result, never by trusting the call that produced it.** A write that returns
 * without throwing is not a write; a PATH entry in this process is not a PATH
 * entry; an endpoint that returns 200 is not an inference endpoint.
 */
export type StepState = 'ok' | 'fixed' | 'failed' | 'skipped';
export interface StepResult {
    name: string;
    state: StepState;
    detail: string;
}
export declare function onPersistedPath(dir: string, machine: string, user: string): boolean;
/**
 * Classify an endpoint probe. The shell needs an OpenAI-compatible /v1, and
 * three different answers all look "up":
 *   - HTML  : a placeholder/marketing host. Renders as "(no response)".
 *   - 200   : suspicious for an UNAUTHENTICATED chat POST -- a real route
 *             refuses. A 200 here means something else is answering.
 *   - 401/400/403/422 : the route exists and is enforcing. THIS is healthy.
 */
export declare function classifyEndpoint(status: number, contentType: string): 'ok' | 'html' | 'wrong';
/** Write a file and CONFIRM by reading it back. Returns false on a silent
 *  no-op, which is what Controlled Folder Access produces. */
export declare function writeVerified(path: string, content: string): boolean;
/** Append a line and CONFIRM it landed. Same reasoning as writeVerified. */
export declare function appendVerified(path: string, marker: string, block: string): boolean;
export interface SetupOptions {
    initScript: string;
    endpointCandidates: string[];
    packCount: number;
}
export declare function runSetup(opts: SetupOptions): Promise<StepResult[]>;
