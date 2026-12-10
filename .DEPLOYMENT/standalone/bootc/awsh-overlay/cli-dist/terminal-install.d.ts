export interface InstallResult {
    ok: boolean;
    path: string | null;
    message: string;
}
/** settings.json lives under a versioned package dir, so it is discovered. */
export declare function findTerminalSettings(localAppData: string): string | null;
/**
 * settings.json is JSONC. Strip only FULL-LINE // comments: a naive strip would
 * also eat the // inside a URL, and this file is the one thing that must never
 * be corrupted -- a malformed settings.json breaks every tab.
 */
export declare function parseJsonc(text: string): unknown;
export declare function installIntoWindowsTerminal(localAppData: string): InstallResult;
/**
 * The opt-in "daemon-owned tab" profile. A tab opened from it runs Claude Code as a
 * `claude-tty` session the harness daemon owns (`awsh harness wrap claude`), so the
 * cockpit, the desk and `tell` can steer it NOW and closing the tab does not end it.
 * Never the default profile: it depends on the daemon, and a default that fails to
 * start would take every new tab with it.
 */
export declare const DAEMON_TAB_PROFILE_GUID = "{6a7e0c35-1d2b-4f58-9e3a-a17c0d5e7b21}";
export declare const DAEMON_TAB_PROFILE_NAME = "Claude (daemon-owned)";
export declare const DAEMON_TAB_COMMANDLINE = "cmd.exe /d /c awsh harness wrap claude";
export declare function daemonTabProfile(): Record<string, unknown>;
export declare function installDaemonTabProfile(localAppData: string): InstallResult;
