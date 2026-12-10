/**
 * Minimal MCP StreamableHTTP client.
 *
 * Talks JSON-RPC to a remote MCP gateway (e.g. https://mcp.aitherium.com/mcp)
 * using the MCP "Streamable HTTP" transport: each request is a POST whose
 * response is either a single `application/json` body or a `text/event-stream`
 * carrying the JSON-RPC reply. No external deps — mirrors client.ts's thin SSE
 * style so the bundle still compiles via `bun build --compile`.
 *
 * Why this exists: the shell's chat backend (genesisUrl) speaks a REST
 * `/tools/call`, but the cloud gateway (config.mcpUrl) speaks the MCP protocol
 * at `/mcp`. When mcpUrl is set we route tool discovery + invocation here so
 * awnode's tools work in-REPL against the cloud workspace.
 */
import type { ShellConfig } from './config.js';
export interface McpToolDef {
    name: string;
    description?: string;
    inputSchema?: Record<string, any>;
}
export interface McpCallResult {
    content?: Array<{
        type: string;
        text?: string;
        [k: string]: any;
    }>;
    isError?: boolean;
    [k: string]: any;
}
export declare class McpHttpClient {
    readonly url: string;
    private token;
    private sessionId;
    private nextId;
    private initialized;
    private initInFlight;
    constructor(url: string, token?: string | null);
    /** Send a JSON-RPC request (or notification) and return its `result`. */
    private rpc;
    /** Read an SSE response body and return the JSON-RPC message matching `id`. */
    private readSseForId;
    /** Initialize the MCP session (idempotent, single-flight). */
    connect(): Promise<void>;
    /** List the tools the authenticated caller is entitled to. */
    listTools(): Promise<McpToolDef[]>;
    /** Invoke a tool by name. Returns the MCP `{content, isError}` result. */
    callTool(name: string, args?: Record<string, any>): Promise<McpCallResult>;
    /** Cheap reachability + auth check. */
    ping(): Promise<boolean>;
}
/**
 * Return a remote MCP client for the active config, or null when no MCP
 * gateway URL is configured (local/Genesis mode uses the chat backend's
 * REST /tools/call instead).
 */
export declare function getRemoteMcpClient(config: ShellConfig | null | undefined): McpHttpClient | null;
/** Drop the cached client (e.g. after logout/endpoint change). */
export declare function resetRemoteMcpClient(): void;
