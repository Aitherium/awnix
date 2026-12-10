/**
 * Knowledge-agent CLI commands — chat, ingest, search, status, and Obsidian sync.
 *
 * A thin REST client for any knowledge agent that speaks this shape (/api/chat,
 * /api/documents/*, /api/stats, /api/obsidian/sync). The agent NAME is a
 * parameter, never a constant: it selects the endpoint config and every label,
 * so one module serves every deployment instead of one module per tenant.
 *
 * Endpoint resolution, in order:
 *   1. $<AGENT>_URL          e.g. agent "acme" -> $ACME_URL
 *   2. $AWSH_KB_URL          one setting for whatever the default agent is
 *   3. ~/.aither/<agent>.json  {"url": "..."}
 *   4. http://localhost:8900
 *
 * Usage:
 *   awsh ingest ./resumes/jane_doe.pdf --agent <name>
 */
export declare function handleKbAgentCommand(args: string[], agent?: string): Promise<void>;
