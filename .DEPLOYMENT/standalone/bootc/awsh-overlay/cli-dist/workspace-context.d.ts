/**
 * workspace-context.ts — which Aitherium workspace (Aitherium, Family/Hearth, a partner
 * world…) this shell's turns are scoped to.
 *
 * Not the same thing as `/workspace switch` (a PROJECT directory, workspace.ts). This is
 * the tenant workspace every workspace_* tool, mail, tasks, secrets and memory call is
 * scoped to. Resolution, first hit wins:
 *   1. AWSH_WORKSPACE (this process only)
 *   2. ~/.aither/awsh-workspace.json  {"label": "..."}   — written by `/workspace use`
 *   3. Desk's tenant / the signed-in account's tenant (awdesk-bridge knownTenantLabel)
 * The label rides every turn as a system addition (grounding.ts) so the agent scopes
 * its tool calls to it; the server still derives scope from the authenticated caller.
 */
export declare function workspaceFile(home?: string): string;
/** Normalise a typed label ("Family Hearth" -> "family-hearth"); null when unusable. Pure. */
export declare function normalizeWorkspaceLabel(raw: string): string | null;
export declare function activeWorkspaceLabel(env?: NodeJS.ProcessEnv, home?: string): string | null;
/** Persist the workspace for later shells. Returns the stored label or null when invalid. */
export declare function setActiveWorkspace(raw: string, home?: string): string | null;
