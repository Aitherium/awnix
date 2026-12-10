/**
 * components.ts — what is INSTALLED on this device, as packs the shell can use.
 *
 * THE POINT. `awsh gobbonet` launches a brain pack. A COMPONENT is the other
 * thing a machine carries: awgym, awrun's queue, awdesk, a llama-server — things
 * with a port, a UI, a few commands. Before 2026-09-06 awsh could not see them:
 * packs.ts reads brain_pack.yaml trees and nothing else, so a brick a user had
 * just `pip install`ed was invisible from the shell that is supposed to be its
 * cockpit.
 *
 * WHY THE DAEMON AND NOT A SECOND LOADER. awdk's addon_manager is the ONE
 * component loader (entry points, ~/.aither/components, the bundled set) and its
 * daemon serves the merged answer at GET /components. Re-reading those YAML
 * files here would be a second copy of the rules, and two copies of one rule
 * drift — that is not a risk, it is what happened to the browser-inference
 * worker while a comment asked people to keep the copies in step. packs.ts's
 * tiny key:value parser cannot read `surfaces:` anyway. So: ask the daemon;
 * when it is not running, SAY so rather than listing nothing.
 *
 * WHAT MAY OPEN. A component's UI is offered only at a plain-http loopback URL
 * (`http://127.0.0.1:<port>`): never a hostname, never https behind the internal
 * CA no browser trusts, never a remote node's loopback. A capability (no port of
 * its own) opens on the host that serves it. Same rules as the Living Desktop's
 * local-components lane — one contract, two consumers.
 */
import type { Pack } from './packs.js';
/** The awdk daemon (adk/daemon_endpoint.py DEFAULT_PORT). 127.0.0.1, never localhost. */
export declare const DAEMON_BASE: string;
export interface ComponentSurfaces {
    ui?: {
        path?: string;
        title?: string;
        icon?: string;
        frame?: boolean;
    };
    mcp?: {
        path?: string;
    };
    commands?: Array<{
        name?: string;
        description?: string;
        run?: string;
        url?: string;
    }>;
}
export interface LocalComponent {
    id: string;
    brick: string;
    name: string;
    type: string;
    hosted_by?: string;
    status: string;
    endpoint: string;
    health_ok: boolean;
    surfaces: ComponentSurfaces;
}
export type ComponentsResult = 
/** nothing answered at the base */
{
    state: 'offline';
    base: string;
    components: [];
}
/** something answered, but not the component API — an awdk older than 2026-09-06
 *  serves its UI pack's index page at every unknown path, which is HTTP 200 and
 *  not JSON. Reporting that as "offline" would send the user to start a daemon
 *  that is already running. */
 | {
    state: 'unsupported';
    base: string;
    components: [];
} | {
    state: 'online';
    base: string;
    port: number;
    components: LocalComponent[];
};
/** Only a plain-http loopback URL may be opened. */
export declare function isOpenableUrl(url: string | undefined | null): url is string;
/** The UI URL for a component, or null when it has none or it is not loopback. */
export declare function componentUrl(c: LocalComponent, hostBase: string): string | null;
/** Ask the daemon. Never throws; `offline` names the base it tried. */
export declare function fetchComponents(base?: string, fetchFn?: typeof fetch): Promise<ComponentsResult>;
/**
 * A component as a Pack the rest of awsh already understands: its `commands`
 * become pack commands, its UI becomes `appUrl`. No `systemPrompt` on purpose —
 * a component does not change the shell's brain, so isUsable() stays false and
 * `awsh <component>` (no --app) does not silently enter a session wearing it.
 * No `appScript` either: the daemon starts components (`adk addon enable`),
 * the shell only ATTACHES to what already answers.
 */
export declare function componentToPack(c: LocalComponent, r: ComponentsResult): Pack | null;
/** Every component the daemon knows that the shell can list, open or command. */
export declare function discoverComponentPacks(base?: string, fetchFn?: typeof fetch): Promise<{
    result: ComponentsResult;
    packs: Pack[];
}>;
/**
 * Open a component's UI in the default browser. Loopback-only by construction
 * (isOpenableUrl), detached, no console window — spawning a console child from
 * a shell is how a window steals focus (gate 1t / DC007).
 */
export declare function openUrl(url: string): Promise<boolean>;
/** Case-insensitive lookup by component id. */
export declare function findComponentPack(name: string, base?: string, fetchFn?: typeof fetch): Promise<Pack | undefined>;
