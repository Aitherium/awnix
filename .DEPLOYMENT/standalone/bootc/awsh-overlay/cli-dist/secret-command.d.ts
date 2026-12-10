/**
 * `/secret` — the aithersecrets / lockbox / Proton Pass vault, from awsh.
 *
 * THREE PLANES, one verb, because they are three different things that all
 * answer "where is my password?" and each was reachable from a different tool:
 *
 *   machine     AitherSecrets (`:8111`, via the Genesis proxy). The service
 *               credentials this box runs on. This is what `adk vault` and the
 *               Python shell's `/secret` plugin talk to; awsh had no path to it.
 *   personal    The caller's own Lockbox (GET /api/genesis/lockbox/user).
 *               `get` reveals one value through the audit-logged read route.
 *   workspace   Workspace-scoped secrets (GET /api/genesis/workspace-secrets/*),
 *               owner/admin, every value read audit-logged.
 *   proton      Proton Pass, READ-THROUGH from the export kept in AitherSecrets.
 *               Items are listed masked (`/api/proton-pass/items`, safe dicts);
 *               a value comes only from `/api/proton-pass/autofill`, which the
 *               server audits. Nothing is copied into our vault — Proton stays
 *               the source of record.
 *
 * A value is printed ONLY by an explicit `get`/`autofill` verb, to stdout, with
 * no decoration, so it can be piped. Every other verb prints names and masks.
 * Error text never carries a value.
 */
import type { FetchLike, VaultClient, VaultEnv } from './lockbox-client.js';
/** The Genesis client this shell already holds, narrowed to what we call. */
export interface SecretBackend {
    get(path: string): Promise<any>;
    post(path: string, body?: Record<string, unknown>): Promise<any>;
    put(path: string, body?: Record<string, unknown>): Promise<any>;
    delete(path: string): Promise<any>;
}
export interface SecretDeps {
    backend?: SecretBackend;
    vault?: VaultClient;
    env?: VaultEnv;
    /** The logged-in session bearer, when this machine is not the vault operator. */
    bearer?: string | null;
    fetchImpl?: FetchLike;
    askHidden?: (prompt: string) => Promise<string>;
    log?: (line: string) => void;
    /** Where a revealed value goes. Separate from `log` so it can be piped. */
    writeValue?: (value: string) => void;
}
export declare const USAGE: string;
/** `--flag value` / `--flag` pairs out of an argv, leaving positionals. Throws on
 *  a flag with no value so a typo cannot silently become a positional. */
export declare function parseFlags(argv: string[]): {
    positional: string[];
    flags: Record<string, string | true>;
};
/** A name that is safe as a path segment and never contains a value-ish blob.
 *  Deliberately the same shape the Lockbox routes enforce. */
export declare function validSecretName(name: string): boolean;
/** Personal Lockbox entries: `{secrets: [{name, stored}]}` or a bare array. */
export declare function parsePersonalSecrets(body: unknown): string[];
/** Workspace keys: `{secrets: [{key, masked, …}]}`. */
export declare function parseWorkspaceKeys(body: unknown): Array<{
    key: string;
    masked?: string;
}>;
/** Proton items: `{data: {items: [...]}}` — `to_safe_dict()`, so no passwords. */
export declare function parseProtonItems(body: unknown): Array<Record<string, unknown>>;
/** Run a `/secret …` line. Returns the process exit code. */
export declare function runSecretCommand(argv: string[], deps?: SecretDeps): Promise<number>;
