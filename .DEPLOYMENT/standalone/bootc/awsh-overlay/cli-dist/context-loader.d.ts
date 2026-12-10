/**
 * Context file loader — reads CLAUDE.md, AGENTS.md, AITHER.md and .claude/rules/*.md
 * from a workspace directory and extracts sections for the AI to use.
 *
 * Loaded contexts are attached to subsequent turns so the AI is aware of:
 *   - Project-specific rules and constraints (from CLAUDE.md)
 *   - Agent definitions (from AGENTS.md)
 *   - Domain knowledge (from AITHER.md)
 *   - Quality gates and procedures (from .claude/rules/*.md)
 */
export interface ContextFileContent {
    /** File path relative to workspace root. */
    file: string;
    /** Raw file contents. */
    content: string;
    /** Parsed sections extracted from markdown. */
    sections: Array<{
        level: number;
        name: string;
        content: string;
    }>;
}
export interface LoadedContexts {
    /** All loaded file contents. */
    files: ContextFileContent[];
    /** Concatenated contents of all files for AI context (ready to prepend to system prompt). */
    fullContent: string;
    /** Brief summary of what was loaded (for user feedback). */
    summary: string;
}
/**
 * Load context files from a workspace directory.
 * Searches for CLAUDE.md, AGENTS.md, AITHER.md at the root, and .claude/rules/*.md.
 * Returns the combined content suitable for injecting into a system prompt.
 */
export declare function loadContextFiles(workspacePath: string): LoadedContexts;
