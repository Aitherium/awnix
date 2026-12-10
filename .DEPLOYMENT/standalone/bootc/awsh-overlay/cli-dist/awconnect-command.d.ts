/**
 * `aither awconnect [install|status|path|pair] [flags…]` — the Awconnect browser
 * extension, from the terminal.
 *
 * A THIN shell-out to `python -m adk.cli awconnect …` (same pattern as
 * `aither claude` and the licensing half of `aither shop`): awdk owns staging
 * (~/.aither/awconnect/current), the verified release download, browser
 * detection and the read-only profile scan. A second implementation here would
 * drift from the one awdesk's tray calls.
 *
 *   aither awconnect                 status (the default)
 *   aither awconnect install         stage it, open chrome://extensions, copy the
 *                                    folder path, watch for the load (120 s)
 *   aither awconnect install --update   refresh the folder in place
 *   aither awconnect status --json
 *   aither awconnect path
 *   aither awconnect pair            pending pairing requests (the default)
 *   aither awconnect pair approve <code>   approve the 6-digit code the extension shows
 *   aither awconnect pair revoke     revoke every paired extension token
 *
 * Without awdk the answer is the one-line install, never a stack trace.
 */
export declare const AWCONNECT_ACTIONS: readonly ["install", "status", "path", "pair"];
/** `adk awconnect pair`'s own subcommands (its argparse choices). */
export declare const AWCONNECT_PAIR_ACTIONS: readonly ["pending", "approve", "revoke"];
/** The Chrome Web Store listing: the one-click install for everyone else. */
export declare const AWCONNECT_WEBSTORE_URL = "https://chromewebstore.google.com/detail/awconnect/peeojgjhjficedkncdejbfnacooodbak";
export declare const AWDK_INSTALL_HINT: string;
export interface AwconnectDeps {
    env?: NodeJS.ProcessEnv;
    log?: (line: string) => void;
    /** Run python with argv; stdio inherited. Returns the exit status (null = could not start). */
    runPython?: (argv: string[]) => number | null;
    /** Can python import adk's awconnect module? (false = no awdk, or one too old). */
    adkReady?: () => boolean;
}
/** The exact argv handed to python. Unknown first words are refused, not forwarded. */
export declare function buildAwconnectArgv(args: string[]): string[] | null;
export declare function awconnectUsage(): string;
export declare function runAwconnectCommand(args: string[], deps?: AwconnectDeps): number;
