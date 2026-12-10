export interface TerminalOptions {
    /** Dev-workspace container to attach to; omitted → shell in the tunnel container. */
    container?: string;
    /** Tunnel host. Default: env AITHER_TUNNEL_URL host, else tunnel.aitherium.com. */
    host?: string;
    /** Pre-obtained JWT; falls back to getActiveToken(). */
    token?: string;
}
/**
 * Connect an interactive terminal. Resolves when the session ends (clean exit,
 * server close, or Ctrl-D). Rejects only on a fatal setup error.
 */
export declare function connectTerminal(opts?: TerminalOptions): Promise<number>;
