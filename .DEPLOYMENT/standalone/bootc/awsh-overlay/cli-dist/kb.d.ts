/**
 * KB CLI commands — chat, ingest, search, status, and Obsidian sync.
 *
 * A client for a knowledge-management service (documents, search, and
 * question-answering over a corpus). The service URL comes from
 * `AITHER_KB_URL`, `~/.aither/kb.json`, or the localhost default.
 *
 * Usage:
 *   aither kb chat "What projects did we do in Texas?"
 *   aither kb ingest ./resumes/john_doe.pdf
 *   aither kb search "bridge engineers with PE"
 *   aither kb status
 *   aither kb sync-obsidian /path/to/vault
 */
export declare function handleKbCommand(args: string[]): Promise<void>;
