/**
 * The daily-driver verbs, wired to the real planes:
 *   awsh agent [name]   tool-using Claude Code agent session via the harness daemon
 *   awsh status         fleet + Atlas board + waiting cards (answer inline)
 *   awsh agents [spawn <name> [prompt]]   the roster + live sessions; spawn one
 *   awsh cards [answer <n> <option> [note]]
 *   awsh board
 * Also the REPL's `/status`, `/agents`, `/cards`.
 *
 * Every verb LOCATES its plane first (gateway-locate.ts) -- the defaults that were
 * wrong on the fleet distro are exactly what this replaces.
 */
type Out = (line: string) => void;
/** Unwrap an MCP `{content:[{text}]}` result into JSON (or the text). */
export declare function unwrapToolResult(result: any): unknown;
/** Call a gateway MCP tool on the LOCATED local gateway (or the configured one). */
export declare function callGatewayTool(tool: string, params: Record<string, unknown>): Promise<unknown>;
export declare function runStatus(out?: Out, interactive?: boolean): Promise<number>;
export declare function runCards(args: string, out?: Out): Promise<number>;
export declare function runBoard(out?: Out): Promise<number>;
/** `agents` lists the roster and live agent sessions; `agents spawn <name> [prompt]` starts one. */
export declare function runAgents(args: string, out?: Out): Promise<number>;
/** `awsh agent …` -- the interactive REPL on a real terminal. */
export declare function runAgent(argv: string[]): Promise<number>;
export {};
