/**
 * Launch a pack's FULL app -- `awsh <pack> --app`.
 *
 * A pack has two halves. The shell half makes awsh wear the pack's opinions;
 * this is the product itself. For GobboNet that is the chat client plus its
 * file server, which reverse-proxies /llm/* and runs detached generation jobs
 * so a reply survives the tab closing.
 *
 * THREE THINGS THIS GETS RIGHT ON PURPOSE, each one a defect somewhere else in
 * this repo already:
 *
 *   1. NO CONSOLE WINDOW. Spawning a console program from a detached process on
 *      Windows allocates a NEW console that TAKES FOCUS -- eating keystrokes
 *      from whatever the user is typing into. That is a standing gate here
 *      (four scheduled tasks were found doing it, one every five minutes), and
 *      an app launcher that steals the cursor is the same defect wearing a
 *      friendlier name.
 *
 *   2. IT WAITS AND THEN LOOKS. Spawn returns as soon as the process EXISTS,
 *      which is not the same as the server listening -- so the browser would
 *      open on a connection error and the launch would report success. This
 *      polls the app's own URL and only claims a launch once something answers.
 *
 *   3. ALREADY-RUNNING IS A SUCCESS, NOT A SECOND COPY. Two file servers on one
 *      port means the second dies immediately and the first keeps serving, so
 *      the failure is invisible and the "launch" did nothing.
 */
export interface AppLaunchResult {
    ok: boolean;
    url?: string;
    detail: string;
    alreadyRunning?: boolean;
    /** Set ONLY on the run that minted it, so it can be shown exactly once. */
    newPassword?: string;
}
/**
 * Is the APP answering here -- not merely "is something listening"?
 *
 * This returned `status < 500` and therefore treated a 404 as a running app.
 * Measured 2026-08-21: an unrelated service already held :8080 and answered a
 * bare 404, so `awsh gobbonet --app` reported "already running" and opened a
 * browser on HTTP ERROR 404. The launcher never even tried to start anything,
 * and the failure was reported as a success.
 *
 * A 404 at the app's OWN url means something is listening and it is not the
 * app. That is a port CONFLICT, which is worse than nothing listening at all,
 * and it has to be distinguishable from both.
 */
export type Liveness = 'app' | 'occupied' | 'silent';
export declare function probe(url: string, timeoutMs?: number): Promise<Liveness>;
/** Back-compat: only a real 2xx counts as up. */
export declare function isUp(url: string, timeoutMs?: number): Promise<boolean>;
/** Poll until the app answers, or give up. Returns whether it came up. */
export declare function waitUntilUp(url: string, totalMs: number, stepMs?: number): Promise<boolean>;
/**
 * Resolve the app script against the tree root, refusing rather than guessing.
 * A relative path that does not exist is a manifest that names something we did
 * not ship -- the same class the deploy gates call a dangling reference.
 */
export declare function resolveAppScript(treeRoot: string, appScript: string, packRoot?: string): string | null;
/**
 * The app's access secret, minting one on a first run.
 *
 * GobboNet stores `salt:hash` -- a salted SHA-256 of a password, never the
 * password -- and refuses to start without it: "[FATAL] No access secret
 * provided. Run launch.bat." Upstream's launcher prompts for that password on
 * first run, which a WINDOWLESS launch cannot do, so the server exited
 * instantly and invisibly and the only symptom was "nothing answered".
 *
 * A generated password is printed ONCE by the caller and stored only as a hash.
 * That is the same contract launch.bat has; the difference is that a prompt
 * nobody can see is not a contract at all.
 */
export declare function ensureAppSecret(secretPath: string): {
    secret: string;
    created?: string;
};
/**
 * Set the app's access password to one the OWNER chose.
 *
 * The launcher mints a random password on a first run so the app can start at
 * all -- upstream prompts for one, which a windowless launch cannot do. But a
 * generated secret with no way to change it is its own trap: the owner is left
 * with a credential they did not choose, cannot remember, and cannot rotate,
 * and only the salted hash is stored so it cannot be recovered either.
 *
 * Same format upstream writes (`salt:hash`, SHA-256 of salt+password), so a
 * password set here works with plain launch.bat and vice versa.
 */
export declare function setAppPassword(treeRoot: string, pack: {
    name: string;
    appSecretFile?: string;
    root?: string;
}, password: string): {
    ok: boolean;
    detail: string;
};
export declare function launchPackApp(treeRoot: string, pack: {
    name: string;
    appScript?: string;
    appUrl?: string;
    root?: string;
    appSecretFile?: string;
    appLlmPort?: string;
    appLlmModel?: string;
    appLlmKeyFile?: string;
    appSidecarScript?: string;
    appSearchPort?: string;
    appSearchService?: string;
}, opts?: {
    waitMs?: number;
}): Promise<AppLaunchResult>;
