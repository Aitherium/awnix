/**
 * `aither listen` and `aither registry` -- what Aither hears on this machine, and what
 * she and every agent can call, load and add.
 *
 *   aither listen                  status first, then the switches (five, then "+N more")
 *   aither listen --all            every switch
 *   aither listen mic on|off       unmute / mute the desk microphone
 *   aither listen dnd on|off       desk do-not-disturb
 *   aither listen --json
 *
 *   aither registry                every agent, ranked, with usage flags
 *   aither registry <agent>        her tools, skills, permissions, settings, what to fix
 *   aither registry can <words>    who can do this, and how
 *   aither registry catalogue [words]   what can be added, with the one-step add
 *   aither registry --full | --json
 *
 * Neither command owns any state. `listen` reads the stores that already decide the
 * answer (the desk's cast.json, ~/.aither/posture.json, the awconnect pairing file) and
 * changes a desk switch only through the desk's own command registry, so the tray, the
 * hotkey and this command can never disagree. Every change is appended to
 * ~/.aither/registry/hearing-audit.jsonl (who, when, what, old, new).
 *
 * `registry` reads the two files the monorepo generator publishes for this machine
 * (`gen_agent_capability_registry.py --usage`): ~/.aither/registry/
 * agent_capability_registry.json and usage.json. Without them the answer is the one
 * command that creates them, never a stack trace.
 */
export declare const VISIBLE_CAP = 5;
type Rec = Record<string, any>;
export declare function aitherHome(env?: NodeJS.ProcessEnv): string;
/** Rank is the caller's; this only caps presentation and reports the real remainder. */
export declare function capList<T>(items: T[], cap?: number): {
    shown: T[];
    more: number;
};
export interface HearingRow {
    key: string;
    label: string;
    value: string;
    detail: string;
    /** true = she is taking something in without being addressed. */
    listening: boolean;
    stored: string;
    /** How to change it from here, or where the control lives. */
    change: string;
}
/** The desk's settings file (Electron userData); DESK_CAST_FILE is its own test seam. */
export declare function deskCastPath(env?: NodeJS.ProcessEnv, platform?: string): string;
export interface HearingSources {
    cast: Rec | null;
    castPath: string;
    posture: Rec | null;
    paired: number | null;
}
export declare function readHearingSources(env?: NodeJS.ProcessEnv): HearingSources;
/** Every switch on this machine, most important first. Unreadable = "unknown", never a guess. */
export declare function hearingRows(src: HearingSources): HearingRow[];
export declare function formatHearing(rows: HearingRow[], all?: boolean): string[];
export interface ListenDeps {
    env?: NodeJS.ProcessEnv;
    print?: (line: string) => void;
    read?: () => HearingSources;
    runDesk?: (id: string) => Promise<unknown>;
    auditPath?: string;
    now?: () => number;
    who?: () => string;
}
/** The two desk switches this command may flip, and the desk command that toggles each. */
export declare const LISTEN_SWITCHES: Readonly<Record<string, {
    command: string;
    label: string;
}>>;
export declare function runListenCommand(args: string[], deps?: ListenDeps): Promise<number>;
export declare const REGISTRY_REFRESH = "python AitherOS/dev/tools/gen_agent_capability_registry.py --usage";
export interface RegistryFiles {
    registry: Rec | null;
    usage: Rec | null;
    dir: string;
}
export declare function readRegistryFiles(env?: NodeJS.ProcessEnv): RegistryFiles;
export declare function registryOverview(reg: Rec, usage: Rec | null, full?: boolean): string[];
export declare function registryAgent(reg: Rec, usage: Rec | null, agent: string, full?: boolean, now?: number): {
    code: number;
    lines: string[];
};
export declare function registryCan(reg: Rec, thing: string): {
    code: number;
    lines: string[];
};
export declare function registryCatalogue(reg: Rec, usage: Rec | null, query: string, full?: boolean): {
    code: number;
    lines: string[];
};
export interface RegistryDeps {
    env?: NodeJS.ProcessEnv;
    print?: (line: string) => void;
    read?: () => RegistryFiles;
}
export declare function runRegistryCommand(args: string[], deps?: RegistryDeps): Promise<number>;
export {};
