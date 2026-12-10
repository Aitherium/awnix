/**
 * `aither backend <list|use|status>` / `/backend <list|use|status>` — manage which
 * LLM backend drives a Claude Code session launched from this shell.
 *
 * This exists because there was NO command anywhere for it: switching Claude Code's
 * own backend (deepseek/kimi-k3/anthropic) lived only as a hand-run PowerShell script
 * two directories deep in one machine's checkout (tools/claude-backend/claude-backend.ps1),
 * unreachable from awsh, from any agent, and from a stranger's install of this package.
 *
 * SAFETY MODEL — copied from .claude/skills/backend-switching/SKILL.md, which is the
 * canonical doctrine; do not let this drift from it:
 *   - Every override lives ONLY in the env of the child `claude` process spawned below.
 *   - NOTHING is ever written to persistent env (User/Machine), settings.json, or
 *     ~/.claude.json. Exit the child and the override is gone — there is nothing to undo.
 *   - `use` always clears every known var first, then applies exactly one profile's
 *     vars — never a mix of two profiles' leftovers.
 *   - Switching one terminal's backend does NOT touch any other running Claude Code
 *     session; there is deliberately no "apply to all sessions" lever.
 *
 * PROFILE SOURCE — this is a PUBLISHED cross-machine package (npm i -g @aitherium/awsh),
 * so no fleet-specific endpoint, token path, or bridge URL is baked in here (that would
 * be dead on every machine but the one that wrote it, and a disclosure on top of that).
 * Profiles load from AITHER_CLAUDE_BACKEND_PROFILES, else ~/.aither/claude-backend/
 * profiles.json (same JSON shape the AitherOS monorepo's own copy uses — see
 * tools/claude-backend/profiles.json there for a worked example incl. deepseek/kimi-k3).
 * With no file present, only the built-in `anthropic` (no vars — your saved login)
 * profile exists, so `backend list` never comes back empty on a stranger's machine.
 */
export interface BackendProfile {
    comment?: string;
    /** Name of an env var already set in this shell (or the parent's env) holding the key. */
    token_env?: string;
    /** Path to a file holding the raw key (trimmed on read). */
    token_file?: string;
    /** Env vars to apply verbatim. `null`/absent means "no overrides" (the anthropic default). */
    vars?: Record<string, string> | null;
}
export type BackendProfiles = Record<string, BackendProfile>;
/**
 * Every var any backend integration on Claude Code is known to touch. Grow this list
 * if a provider's docs introduce a new one — `status` and `use` both key off it, and a
 * var missing from here is a var `use` cannot clear before applying the next profile.
 */
export declare const ALL_VARS: readonly ["ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_MAX_OUTPUT_TOKENS", "CLAUDE_CODE_DISABLE_1M_CONTEXT", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_SKIP_VERTEX_AUTH", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "MAX_THINKING_TOKENS", "MAX_MCP_OUTPUT_TOKENS", "ENABLE_TOOL_SEARCH", "CLAUDE_CODE_DISABLE_ARTIFACT"];
export declare function profilesPath(env?: NodeJS.ProcessEnv): string;
/** Load profiles from disk, merged onto the built-in default so `anthropic` always exists. */
export declare function loadProfiles(path?: string): BackendProfiles;
/** Resolve a profile's auth token from token_env or token_file. Never logs the value. */
export declare function resolveToken(p: BackendProfile, env?: NodeJS.ProcessEnv): string | undefined;
export interface BackendArgs {
    sub: 'list' | 'use' | 'status' | 'help';
    profileName: string;
    help: boolean;
}
export declare function parseBackendArgs(argv: string[]): BackendArgs;
export declare function backendUsage(): string;
export declare function runBackendCommand(argv: string[]): Promise<number>;
