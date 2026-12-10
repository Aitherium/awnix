/**
 * `/devices` — this account's devices, and adding one, from inside the shell.
 *
 * Like `/rc`, an ALIAS for the awdk verb, not a second implementation:
 *
 *   /devices            -> adk devices list
 *   /devices add        -> adk devices add   (mints a single-use pairing code bound to
 *                          you, prints it with `adk pair <code>`, a QR of the installer
 *                          link for a phone or Steam Deck, and waits for the device)
 *   /devices <verb> ... -> adk devices <verb> ...   (status, rm, command, command-log)
 *
 * The sign-in, the Identity calls and the refusals (402 subscription, 403 device cap)
 * live in awdk's `adk devices`; its argparse is the only validator, so flags are
 * forwarded verbatim. Without `adk` on PATH this prints the install line and returns 2,
 * the same named refusal `awsh rc` gives.
 */
/** The line to copy when awdk is missing. */
export declare const DEVICES_INSTALL_LINE = "pip install awdk && adk devices";
/** `adk devices` argv for what the person typed after `/devices`. */
export declare function devicesArgv(argv: string[]): string[];
export type DevicesSpawn = (cmd: string, args: string[]) => Promise<number | null>;
export interface DevicesDeps {
    spawn?: DevicesSpawn;
    platform?: string;
    log?: (line: string) => void;
}
/** Run `adk devices …`; returns its exit code, or RC_MISSING_EXIT without awdk. */
export declare function runDevicesCommand(argv: string[], deps?: DevicesDeps): Promise<number>;
