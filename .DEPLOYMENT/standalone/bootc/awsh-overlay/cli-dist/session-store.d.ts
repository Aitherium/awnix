/**
 * SessionStore — Save/resume CLI conversations.
 *
 * Sessions stored in ~/.aither/sessions/ as JSON.
 */
export interface SessionMessage {
    role: string;
    content: string;
    timestamp?: string;
    /** Assistant-turn metadata (best-effort). */
    model?: string;
    tools?: string[];
    tokens?: number;
}
export interface SessionEntry {
    sessionId: string;
    agent: string;
    messages: SessionMessage[];
    createdAt: string;
    updatedAt: string;
}
export declare function saveSession(session: SessionEntry): void;
export declare function loadSession(id: string): SessionEntry | null;
export declare function listSessions(limit?: number): Array<{
    sessionId: string;
    agent: string;
    messageCount: number;
    updatedAt: string;
}>;
export declare function deleteSession(id: string): boolean;
export interface TurnMeta {
    model?: string;
    tools?: string[];
    tokens?: number;
}
/**
 * Append a completed chat turn (user + assistant) to the session transcript,
 * persisting it locally AND pushing the FULL transcript to remote. This is what
 * makes `--continue` / `--resume` / `/export` / `/chats` actually work — before
 * this, only user prompts were synced and nothing was written locally.
 */
export declare function recordTurn(sessionId: string, agent: string, user: string, assistant: string, meta?: TurnMeta): SessionEntry;
/** Most-recently-updated local session id (for `--continue`). */
export declare function mostRecentSessionId(): string | null;
/** A compact "conversation so far" string for the session_context channel. */
export declare function buildContextSummary(messages: SessionMessage[], maxTurns?: number, maxChars?: number): string;
/** Total recorded assistant tokens for a session. */
export declare function sessionTokens(entry: SessionEntry): number;
/** Render a transcript as Markdown (for /export). */
export declare function transcriptMarkdown(entry: SessionEntry): string;
export declare function configureRemoteSync(genesisUrl: string, authToken: string | null): void;
export declare function syncSessionToRemote(session: SessionEntry): Promise<void>;
export declare function loadRemoteSession(sessionId: string): Promise<SessionEntry | null>;
export declare function listRemoteSessions(limit?: number): Promise<Array<{
    sessionId: string;
    agent: string;
    messageCount: number;
    updatedAt: string;
    clientType: string;
}>>;
