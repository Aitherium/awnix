/** Mirror AitherShell's avatar state onto the awdesk desktop overlay (Aitherium/aitheros-ui apps/desk; formerly
 * Persona -- renamed 2026-09-06, owner decision, `.claude/skills/awdesk-avatar`).
 *
 * awdesk listens on 127.0.0.1:47931 by default (47831 fell inside a Windows reserved TCP
 * range). The aitheros launcher publishes the port it ACTUALLY bound via
 * AITHERSHELL_AWDESK_URL, so never assume the default. The
 * fire-and-forget `/events` calls have a short timeout: if Persona is not installed or not
 * running, the shell behaves exactly as before — no errors, no latency (failures latch a
 * cooldown so a dead endpoint is not re-probed on every token). The `/mcp` calls behind the
 * `/desk` command are request/response and DO surface their errors, because a silent
 * failure there reads as "the feature does nothing". Disable with AITHERSHELL_AWDESK=0
 * (the pre-rename AITHERSHELL_PERSONA* names are still read as a fallback for one release).
 *
 * Two vocabularies, deliberately: `/events` takes UPPERCASE names (FINGER_GUN) and the MCP
 * tool schema takes lowercase-hyphenated ones (finger-gun). normalizeAnimationName is the
 * only place that conversion lives.
 */
/** The workspace label this PC belongs to, or null: Desk's own tenant file
 *  (~/.aither/desk-tenant.json, one label under aitherium.com) first, then the signed-in
 *  account's canonical tenant id (`tnt_<label with - as _>`) in ~/.aither/auth.json.
 *  Same lookup as awdk's adk.desk_release.known_tenant_label. */
export declare function knownTenantLabel(home?: string): string | null;
/** The one "how to update Desk" sentence (identical in awsh, awdk and the MCP tool).
 *  Never a raw command: Desk updates itself, or the workspace setup page reinstalls it. */
export declare function deskUpdateHint(label?: string | null): string;
/** Voice (or synced reveal) started — Persona begins its talk/lip-sync state. */
export declare function personaSpeaking(): void;
/** Turn finished — Persona settles back to idle. */
export declare function personaIdle(): void;
/** Amplitude 0..1 while audio plays; drives Persona's mouth directly. */
export declare function personaLevel(level: number): void;
/** The `/events` (UPPERCASE) names of Persona's built-in clips, in menu order. The MCP
 *  tool enum is the lowercase-hyphenated form of exactly this set — a test pins that, so a
 *  clip added to one vocabulary and not the other fails rather than silently no-ops. */
export declare const PERSONA_ANIMATIONS: readonly ["IDLE", "GREETING", "TALK", "HAPPY", "FINGER_GUN", "DANCE"];
/**
 * Convert whatever the user typed into the name the MCP tool schema accepts.
 *
 * `FILE:` packs keep their case — they are real filenames on disk and `MyPose.vrma` is not
 * `mypose.vrma`. Everything else is lowercased and underscore→hyphen, so `FINGER_GUN`
 * (the `/events` spelling, which is what Persona's docs show) reaches the tool as
 * `finger-gun`.
 */
export declare function normalizeAnimationName(name: string): string;
/**
 * Is this a clip Persona will actually play?
 *
 * Measured live 2026-07-29: `play_animation` with a junk name returned SUCCESS and played
 * nothing, so `/persona anim <typo>` printed "Played ✓" over a no-op. Persona now refuses
 * unknown clips at source, but the shell validates too — the two halves ship separately and
 * an older Persona is the common case.
 */
export declare function isValidAnimation(name: string): boolean;
/**
 * Built-ins first, then whatever `list_animations` reported that is actually playable.
 *
 * Falls back to the built-ins when the reply is missing or junk (an older Persona has no
 * `list_animations` tool): printing NOTHING would read as "no animations installed", which
 * is the same silent-empty failure the roster parse bug produced.
 */
export declare function mergeAnimationList(raw: unknown): string[];
export declare function personaEmotion(emotion: string): void;
/** Check if Persona is running and responding to health checks. */
export declare function personaHealthy(): Promise<boolean>;
/**
 * Decode an MCP Streamable-HTTP reply, which may be plain JSON *or* SSE.
 *
 * The transport picks per request; a client that assumes JSON gets a parse error on the
 * other shape. The LAST `data:` frame is the answer — earlier ones are keepalives and
 * progress notifications. An event-stream with no data frame THROWS rather than returning
 * undefined, because `undefined` downstream reads as an empty-but-successful result.
 */
export declare function parseMcpBody(contentType: string, text: string): any;
/**
 * Read `list_characters`, whatever shape it comes back in.
 *
 * Persona returns `{active, characters[]}`; the caller used to ask `Array.isArray(parsed)`
 * and fall back to `[]`, which printed "no characters installed" against a live install
 * holding 71 of them. Junk never throws and never invents entries — an empty roster from
 * junk is honest, an invented one is not.
 */
export declare function normalizeCharacterList(raw: unknown): {
    active: string | null;
    characters: string[];
};
/** Get awdesk status and available characters. */
export declare function getAwdeskStatus(): Promise<{
    running: boolean;
    status?: Record<string, any>;
    characters?: string[];
    active?: string | null;
    error?: string;
}>;
/** Set awdesk's displayed character. */
export declare function setAwdeskCharacter(name: string): Promise<void>;
/** Show, hide, or toggle the Persona window. */
export declare function personaWindowAction(action: 'show' | 'hide' | 'toggle'): Promise<void>;
/** Play one clip. Rejects an unknown name CLIENT-side — see isValidAnimation. */
export declare function playAwdeskAnimation(name: string): Promise<string>;
/** Every clip play_animation can play: the built-ins plus installed .vrma packs. */
export declare function listAwdeskAnimations(): Promise<string[]>;
/** Switch the window to the character assigned to an agent. Returns that character, or
 *  null when the agent has no assignment (which is NOT an error — it is a thing to fix). */
export declare function setAwdeskAgent(agent: string): Promise<string | null>;
/** Read which character each agent is assigned to. */
export declare function listAwdeskAgentAvatars(): Promise<Record<string, string>>;
/** Render the live 3D character into AitherShell portrait frames. Returns whatever the
 *  exporter reported (frame counts / output dir) so the caller can prove it wrote. */
export declare function exportAwdeskToShell(): Promise<Record<string, any>>;
/** Get fleet status from the desk bridge. Returns the status object or throws. */
export declare function fleetStatus(fresh?: boolean): Promise<Record<string, any>>;
/** The pill word, derived from reality (counts + masks), same rule as the desk and adk. */
export declare function classifyFleet(status: Record<string, any> | null | undefined): string;
/** One line from a fleet verdict — counts, GPU + who holds it, HOLD, doors.
 *  The bridge attaches `gpu_holders` (Windows counters) and `surfaces` (probed
 *  doors) to every status; this prints them the way adk's summary does, so
 *  awsh, adk and the desk tooltip read the same sentence. */
export declare function summarizeFleet(status: Record<string, any> | null | undefined): string;
/** Raise one of awdesk's desktop surfaces, or read which are open. No bearer:
 *  it raises a window on the owner's own screen (same class as /fleet/open). */
export declare function deskDesktop(surface: 'overlay' | 'app' | 'status'): Promise<Record<string, any>>;
/** One row of the desk's command registry (electron/command-registry.cjs). */
export interface DeskCommand {
    id: string;
    label: string;
    group: string;
    prompt?: {
        placeholder: string;
    };
}
/**
 * The desk's OWN command list -- the rows its tray, its avatar menu and its Ctrl+K
 * palette are rendered from. `/desk` used to carry a hand-written verb list here,
 * which is how a terminal and a tray end up naming the same action differently (or
 * one of them not having it at all: the AitherOS Online overlay was reachable from
 * awsh for a week while no menu on the desk itself could open it).
 */
export declare function deskCommands(): Promise<DeskCommand[]>;
/** Run one by id. A refusal (unknown id) carries the desk's own sentence. */
export declare function deskRunCommand(id: string, arg?: string): Promise<Record<string, any>>;
/** Control the fleet: send an action (down, up, gaming, resume, adopt, etc).
 *  Returns the result object or throws. */
export declare function fleetControl(action: string): Promise<Record<string, any>>;
/** Send text to the desk Command agent, returns the command id immediately or throws. */
export declare function deskCommand(text: string): Promise<string>;
/** Get command history (the tail of recent commands with their replies). */
export declare function deskCommandHistory(limit?: number): Promise<Array<{
    id: string;
    at: string;
    source: string;
    text: string;
    reply?: string;
    kind?: string;
}>>;
