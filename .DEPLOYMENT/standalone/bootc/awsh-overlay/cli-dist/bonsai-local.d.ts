/**
 * `aither bonsai` — run Bonsai locally on llama.cpp, from the shell.
 *
 * WHY THIS EXISTS. The whole local-inference chain already existed — weights on
 * weights.aitherium.com, llama.cpp as the runtime, `POST /compute/backends/register` to join
 * the compute fabric — and none of it was reachable from AitherShell. The only way in was a
 * runbook a human read and retyped, which is the shape this repo has a standing rule against:
 * an agent that hands the owner a command has not automated anything.
 *
 * So this DOES the steps rather than printing them: sizes the model to the machine it is on,
 * resumes the download, starts the server, waits until it actually answers, and registers it.
 *
 * Intercepted in main.ts BEFORE backend resolution, for the same reason as `harness`, `room`
 * and `well`: llama.cpp is a HOST process and is reachable when Genesis and the container
 * fleet are not. Making local inference wait on a chat backend would take it away exactly
 * when it is most useful — a dead fleet is the moment you want a model on your own machine.
 */
/** Where weights land. Shared with the selfhost-bonsai skill so the two agree. */
export declare const MODELS_DIR: string;
/** llama.cpp's default OpenAI-compatible port; adk discovers a local endpoint here. */
export declare const DEFAULT_PORT = 8080;
export interface BonsaiModel {
    id: string;
    file: string;
    /** Real download size in MB — the HF blob sizes the catalogue is built from. */
    sizeMb: number;
    /** Working-set RAM for CPU inference, GB. Weights + KV, no swap. */
    ramGb: number;
    blurb: string;
    /**
     * Which llama.cpp can actually SERVE this file.
     *
     * Omitted = stock. `prism` means the PrismML fork and nothing else: Bonsai 2
     * carries Walsh-Hadamard-rotated PTQ1_0/PQ2_0 weights, and stock llama.cpp
     * LOADS them and emits fluent gibberish -- healthy /health, wrong tokens, no
     * error and no refusal. That is the one failure mode a CLI must never hand
     * someone silently, so `start` checks this before it spawns anything.
     */
    runtime?: 'prism';
}
/**
 * The four sizes, in the order a picker should offer them.
 *
 * Sizes are the REAL blob sizes, not estimates — the same numbers the browser catalogue and
 * the weight-lane gate use. Keeping one set of numbers matters: a recommendation computed
 * from a wrong size sends someone into a download their machine cannot hold, and the failure
 * lands minutes later as an OOM rather than as a refusal.
 */
export declare const BONSAI_MODELS: BonsaiModel[];
/** Where to get the one runtime that serves Bonsai 2. */
export declare const PRISM_FORK_URL = "https://github.com/PrismML-Eng/llama.cpp";
export declare function findModel(id: string): BonsaiModel | undefined;
/**
 * Largest model whose working set fits in `ramGb`, with headroom.
 *
 * Deliberately conservative (60% of total RAM): the working set is weights + KV cache + the
 * OS + whatever else the machine is doing, and a model that swaps is not slow, it is unusable.
 * Never returns undefined — the 1.7B is the floor, because refusing to recommend anything on
 * a small machine is worse than recommending the one that runs there.
 */
export declare function recommendModel(ramGb: number): BonsaiModel;
/**
 * The fork identifies itself: `llama-server --version` prints the commit it was
 * built from, and PrismML's `prism` branch is pinned at 5d80cff (release
 * prism-b10687-5d80cff, the commit our own image reports). Stock llama.cpp
 * prints a different commit and carries no PTQ1_0 types at all.
 */
export declare const PRISM_FORK_COMMIT = "5d80cff";
/** Ask the binary what it is. Returns the `--version` text, or '' if it cannot run. */
export declare function probeLlamaServerVersion(bin: string): string;
/**
 * Does the llama-server we are about to spawn understand Bonsai 2?
 *
 * The first version matched /prism/i against the BINARY PATH. That passes
 * `/home/prism/llama.cpp/build/bin/llama-server` (a user named prism running
 * stock) and `~/src/prism-eval/llama.cpp/...` (a stock clone in a directory
 * that mentions the word), and delivers precisely the silent gibberish the gate
 * exists to stop. A path is a name someone typed; `--version` is what the
 * binary IS, and the fork's commit is cheap to read.
 *
 * Order: AITHER_PRISM_RUNTIME=1 is the explicit override for a build whose
 * --version we cannot trust (a rebased fork, a renamed binary). Otherwise the
 * binary is asked, and a probe that cannot run or does not name the fork's
 * commit is a refusal -- the same refusal text the caller already prints.
 */
export declare function prismRuntimeDeclared(env?: NodeJS.ProcessEnv, probe?: (bin: string) => string): boolean;
export declare function formatMb(mb: number): string;
/** Is something answering an OpenAI-compatible endpoint on this port? */
export declare function probeLocal(port: number): Promise<{
    up: boolean;
    models: string[];
}>;
export declare function runBonsaiCommand(args: string[], genesisUrl: string): Promise<number>;
