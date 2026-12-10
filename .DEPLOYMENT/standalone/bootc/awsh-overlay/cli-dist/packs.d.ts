/**
 * packs.ts — `awsh <pack>` launches the shell wearing a different brain.
 *
 * THE POINT. A pack is what makes this an ALT SHELL rather than one assistant
 * with a costume: `awsh gobbonet` starts a session whose persona, house rules and
 * default agent come from that pack, the way `bash` and `fish` are the same idea
 * with different opinions. The pack is data, so adding one is a file, not a
 * release.
 *
 * WHERE PACKS LIVE. Two roots, on purpose, and both are read:
 *   - awdk/adk/packs/<name>/brain_pack.yaml   — the agent packs awdk already ships
 *   - AitherOS/Library/packs/<name>/…         — the platform's own pack library
 * Neither is authoritative over the other; the first match by name wins and the
 * resolver says which root it came from, so a shadowed pack is visible rather
 * than mysterious.
 *
 * WHY THE PARSER IS TINY AND NOT js-yaml. This package ships to npm and its
 * dependency list is its install cost; a YAML engine to read four top-level keys
 * is not worth it. So this reads exactly the shape brain_pack.yaml uses — plain
 * `key: value` and `key: |` block scalars at the top level — and IGNORES
 * everything else rather than guessing. A pack whose prompt does not parse is
 * reported as unusable, never silently launched with an empty brain: a shell that
 * says it loaded a persona and did not is worse than one that refuses.
 */
/** One command a pack contributes. `run` executes a shell command from the
 *  repo root; `url` opens a browser. A command with neither is refused at
 *  parse time rather than registered as a no-op -- a menu entry that does
 *  nothing is worse than an absent one, because the user cannot tell. */
export interface PackCommand {
    name: string;
    description?: string;
    run?: string;
    url?: string;
}
export interface Pack {
    /** Directory name — what the user types. */
    name: string;
    /** Script that launches the pack's FULL app, relative to the tree root. */
    /** Commands this pack contributes to the shell. Optional: a pack that
     *  declares none behaves exactly as before. */
    commands?: PackCommand[];
    appScript?: string;
    /** URL the app serves once it is up, polled to prove it started. */
    appUrl?: string;
    /** File holding the app's access secret, relative to the tree root. */
    appSecretFile?: string;
    /** Backend the app's inference proxy should target. */
    appLlmPort?: string;
    appLlmModel?: string;
    /** File holding the bearer for that backend (supports a leading ~). */
    appLlmKeyFile?: string;
    /** A companion process started alongside the app (e.g. its search proxy). */
    appSidecarScript?: string;
    appSearchPort?: string;
    appSearchService?: string;
    /** Human title from the manifest, if it carries one. */
    title?: string;
    /** Agent identity the backend should adopt (`persona` on the genesis path). */
    identity?: string;
    /** The system prompt. A pack without one is not usable. */
    systemPrompt?: string;
    /** Absolute path to the manifest, so a confused user can go read it. */
    manifest: string;
    /** Which root it came from, so shadowing is visible. */
    root: string;
}
/**
 * Every place to look for packs, in priority order.
 *
 * A UNION, deliberately, deduped by name in discoverPacks(): an explicitly-set
 * root and the tree awsh was built from can BOTH be right, and letting either
 * one hide the other is what produced the stale-pointer failure above. A pack
 * that exists should be listed; which copy wins is a separate question, settled
 * by first-wins ordering.
 */
export declare function packRoots(repoRoot: string): string[];
/**
 * Parse the handful of top-level keys a pack manifest carries.
 *
 * Deliberately narrow: `key: value` and `key: |` block scalars at indent 0. A
 * nested structure is skipped rather than half-read, because a half-read prompt
 * is the failure this whole file exists to avoid.
 */
export declare function parseManifest(text: string): Record<string, string>;
/** Parse a `commands:` list out of a manifest.
 *
 * Separate from parseManifest on purpose: that is a flat key -> string
 * reader and cannot express a list of maps. Pulling in a general YAML
 * parser would change how all 82 packs are read to serve a block none of
 * them use yet, so this reads the one block it needs and nothing else.
 *
 * Shape:
 *     commands:
 *       - name: docs
 *         description: Open the handbook
 *         url: https://example.invalid/handbook
 */
export declare function parsePackCommands(text: string): PackCommand[];
/** Every pack on disk, first root wins on a name clash. */
export declare function discoverPacks(repoRoot: string): Pack[];
/** A pack is usable only if it can actually change how the shell behaves. */
export declare function isUsable(p: Pack): boolean;
export declare function findPack(repoRoot: string, name: string): Pack | undefined;
/**
 * Should a bare argument be treated as "launch this pack"?
 *
 * `awsh gobbonet` must launch the pack, while `awsh what is gobbonet` must stay
 * an ordinary question. The discriminator is deliberately strict — ONE argument,
 * no spaces, and an EXACT match against a pack that is actually usable — because
 * the cost is asymmetric: mistaking a question for a pack launch drops the user
 * into a session they did not ask for and silently discards what they typed,
 * whereas mistaking a pack name for a question just answers it.
 */
/** Did the user ask for the pack's FULL app rather than the shell? */
export declare function wantsApp(args: string[]): boolean;
/** Did the user ask to SET the app's password? Returns the new one, or null. */
export declare function wantsSetPassword(args: string[]): string | null;
export declare function looksLikePackLaunch(args: string[]): string | null;
/** `--self-test` — every claim above, driven by fixtures rather than the disk. */
export declare function selfTest(): string[];
