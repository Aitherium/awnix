/**
 * offline.ts -- config layers and the offline switch.
 *
 * On a machine image (awnix) the vendor ships defaults that the user never edits, and an
 * operator overrides them per machine. So the config is layered, lowest first:
 *
 *   /usr/lib/awsh/shell.yaml < /usr/lib/awsh/shell.d/*.yaml (name order)
 *   < /etc/awsh/shell.yaml < ~/.aither/shell.yaml < environment
 *
 * Every layer is flat `key: value`; CRLF is tolerated. On Windows the system paths do not
 * exist, so only the user file applies -- exactly the old behaviour.
 *
 * `offline: true` (or AITHER_OFFLINE=1) means awsh never tries a cloud endpoint: no cloud
 * rung at startup, no mid-turn cloud failover, no pinned remote api_url, no identity lookup
 * off the box (`whoami`), no crash report (Genesis or `gh issue create`). An explicit
 * AITHER_OFFLINE=0 turns it off. Callers outside the resolver ask `shellIsOffline()`.
 */
export interface ConfigLayer {
    path: string;
    present: boolean;
    keys: string[];
}
export interface LayeredConfig {
    /** Merged file values (environment NOT applied; callers read env per key). */
    values: Record<string, string>;
    /** key -> the file that set it. */
    sources: Record<string, string>;
    layers: ConfigLayer[];
    /** Layers that exist but could not be read. Non-empty = could not judge. */
    unreadable: string[];
}
/** Flat `key: value` lines -- the grammar shell.yaml has always used. */
export declare function parseFlatConfig(content: string): Record<string, string>;
/** Paths of every layer, lowest precedence first. `root` prefixes the system paths. */
export declare function systemConfigLayers(opts: {
    home: string;
    root?: string;
}): string[];
/** Read and merge the file layers. Never throws. */
export declare function loadLayeredConfig(opts: {
    home: string;
    root?: string;
}): LayeredConfig;
/** Is this shell offline? Environment wins in both directions; otherwise the file says. */
export declare function isOffline(env: NodeJS.ProcessEnv, fileCfg: Record<string, string>): boolean;
/** Offline right now, from the environment and every config layer. Never throws: an
 *  unreadable layer counts as not setting `offline` (the doctor reports it). */
export declare function shellIsOffline(env?: NodeJS.ProcessEnv, opts?: {
    home?: string;
    root?: string;
}): boolean;
/** Loopback only: 127.0.0.0/8, ::1, localhost. A LAN address is NOT loopback here --
 *  on an air-gapped box a LAN listener is still an open port. */
export declare function isLoopbackUrl(url: string): boolean;
