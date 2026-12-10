/**
 * GENERATED -- do not edit. The agent fairy palette, verbatim from the canonical
 * AitherOS/config/agent-fairies.json (the desk, aitherium.com and the Discord bots
 * draw from the same file). Embedded as TS, not shipped as JSON, because the npm
 * package ships only dist JS and the bun standalone binary carries no files.
 * check_agent_fairy_palette.py AFP001 fails when it drifts; to refresh, run
 * `python AitherOS/dev/tools/check_agent_fairy_palette.py --write-awsh`.
 */
export declare const AGENT_FAIRIES: {
    readonly version: 1;
    readonly about: "The agent fairy palette: one entry per agent, shared by the desk fairy (Aitherium/awdesk electron/agent-fairies.json), the aitherium.com web fairy (AitherVeil) and the Discord avatars (D:/aither-media/fairy-avatars/tools/render_fairies.py). Canonical copy: config/agent-fairies.json in the platform repo. color = the Discord role colour; core = the white-hot centre; glow = the outer bloom; wings = petal|swept; ring = a ring-shaped outer glow; sparkles = the owner's glints.";
    readonly default: "aither";
    readonly aliases: {
        readonly demi: "demiurge";
        readonly owner: "aither";
        readonly aitherium: "aither";
    };
    readonly crewColor: {
        readonly rule: "An agent with no entry below (a crew agent raising cards) gets ONE stable colour on every surface: h = FNV-1a 32-bit (offset 0x811c9dc5, prime 0x01000193) of the trimmed lowercased name, mod 360; colour = hsl(h, 70%, 60%) as #rrggbb (each channel rounded). Generic harness names (claude-code, claude, codex, agent, session, unknown) are not agents and get no fairy. Every implementation must reproduce these vectors.";
        readonly vectors: {
            readonly a: "#e05281";
            readonly aeon: "#52dce0";
            readonly chaos: "#e0c152";
            readonly "sample-agent": "#52e07f";
            readonly plutus: "#52cde0";
            readonly viviane: "#52e0d0";
            readonly "zeta crew": "#e06552";
        };
    };
    readonly agents: {
        readonly aither: {
            readonly label: "Aither";
            readonly color: "#38bdf8";
            readonly core: "#fff6dc";
            readonly glow: "#ffc857";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: true;
        };
        readonly atlas: {
            readonly label: "Atlas";
            readonly color: "#a3a3a3";
            readonly core: "#ffffff";
            readonly glow: "#a3a3a3";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly demiurge: {
            readonly label: "Demiurge";
            readonly color: "#06b6d4";
            readonly core: "#ffffff";
            readonly glow: "#06b6d4";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly lyra: {
            readonly label: "Lyra";
            readonly color: "#8b5cf6";
            readonly core: "#ffffff";
            readonly glow: "#8b5cf6";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly iris: {
            readonly label: "Iris";
            readonly color: "#f59e0b";
            readonly core: "#ffffff";
            readonly glow: "#f59e0b";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly saga: {
            readonly label: "Saga";
            readonly color: "#f472b6";
            readonly core: "#ffffff";
            readonly glow: "#f472b6";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly vera: {
            readonly label: "Vera";
            readonly color: "#10b981";
            readonly core: "#ffffff";
            readonly glow: "#10b981";
            readonly wings: "petal";
            readonly ring: false;
            readonly sparkles: false;
        };
        readonly hera: {
            readonly label: "Hera";
            readonly color: "#38bdf8";
            readonly core: "#ffffff";
            readonly glow: "#7dd3fc";
            readonly wings: "swept";
            readonly ring: true;
            readonly sparkles: false;
        };
    };
};
