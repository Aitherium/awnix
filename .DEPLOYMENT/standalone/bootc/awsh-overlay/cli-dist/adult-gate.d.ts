/**
 * Adult-content gate for AitherShell.
 *
 * Every adult surface in the shell — gated safety tiers, NSFW model listings,
 * the lockbox hint — asks this before printing anything that names them.
 *
 * The gate has TWO halves on the platform (an explicit opt-in AND age
 * verification) and both live server-side; this module only reads the verdict.
 * It NEVER derives the verdict from `config.safetyLevel`: a session can be
 * running at `unrestricted` for reasons unrelated to disclosure, and that was
 * the check the shell used before — which is why `/imagine models` announced
 * "N NSFW model(s) hidden" to accounts that had never opted in.
 *
 * Order of resolution:
 *   1. Genesis `GET /safety/config/user/adult-content` (authoritative)
 *   2. `~/.aither/adult_content.json` mirror (offline / no backend)
 *   3. CLOSED
 *
 * Every failure path returns false. A gate that cannot be read is a gate that
 * stays shut.
 */
/** Tiers that only exist once the gate is open. */
export declare const ADULT_TIERS: string[];
/** Read the on-disk mirror written by the platform when the toggle changes. */
export declare function readAdultGateMirror(): boolean;
/**
 * Whether adult surfaces may be shown in this session.
 *
 * `client` is the GenesisClient; typed loosely so this module stays importable
 * from commands.ts without a cycle.
 */
export declare function isAdultContentVisible(client?: {
    get: (path: string) => Promise<unknown>;
}): Promise<boolean>;
/** Drop the cache — call after any command that changes the gate. */
export declare function invalidateAdultGate(): void;
/** Strip age-gated tiers from a list unless the gate is open. */
export declare function filterAdultTiers<T>(tiers: T[], idOf: (tier: T) => string, visible: boolean): T[];
