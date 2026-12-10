/**
 * Background Job Manager for AitherShell.
 *
 * Allows long-running tasks (forge, swarm, chat with agents) to execute
 * in the background while the REPL remains interactive. Jobs collect their
 * output silently and notify the shell on completion.
 *
 * IMPORTANT: Background jobs NEVER write to stdout/stderr directly.
 * All output is collected into job.output[] and read via /jobs <id>.
 * This prevents background tasks from corrupting the interactive prompt.
 *
 * Also includes server-backed job support (expeditions) that arrive via
 * /chat/session-events SSE. Server jobs have UUID ids; users interact
 * via the first 8 characters (id8).
 */
import type { GenesisClient, StreamChatOpts } from './client.js';
import type { StreamPump } from './stream-pump.js';
/** Server-backed expedition (durable job). */
export interface ServerExpedition {
    id: string;
    title: string;
    status: 'running' | 'completed' | 'failed' | 'paused';
    owner: string;
    created_at: string;
    result_summary?: string;
}
/** Blocking gate in an expedition. */
export interface BlockingGate {
    id: string;
    type: string;
    description: string;
    question?: string;
}
export type JobStatus = 'running' | 'completed' | 'failed' | 'cancelled';
export type JobKind = 'chat' | 'forge' | 'swarm' | 'command';
export interface Job {
    id: number;
    kind: JobKind;
    label: string;
    status: JobStatus;
    startedAt: Date;
    finishedAt: Date | null;
    output: string[];
    error: string | null;
    abortController: AbortController | null;
    /** Set for a foreground chat suspended with Ctrl+Z; `/fg` takes it back. */
    pump?: StreamPump | null;
    /** The full prompt of a suspended chat, for the turn record on /fg. */
    prompt?: string;
}
type NotifyFn = (job: Job) => void;
/** Register a callback that fires when any background job completes. */
export declare function setJobNotifier(fn: NotifyFn): void;
/** Get all jobs (most recent first). */
export declare function listJobs(): Job[];
/** Get a single job by ID. */
export declare function getJob(id: number): Job | undefined;
/** Get count of currently running jobs. */
export declare function runningCount(): number;
/** Cancel a running job. */
export declare function cancelJob(id: number): boolean;
/** Prune completed/failed/cancelled jobs older than `maxAge` ms (default 30 min). */
export declare function pruneJobs(maxAge?: number): number;
/**
 * Launch a streaming chat in the background.
 * Returns the job immediately; the stream runs asynchronously.
 *
 * Consumes the SSE stream silently — no stdout writes, no spinners.
 * Content and trace info are collected into job.output[].
 */
export declare function launchChatJob(client: GenesisClient, message: string, opts?: StreamChatOpts & {
    label?: string;
}): Job;
/**
 * Adopt a foreground chat stream that the user suspended with Ctrl+Z. The
 * pump keeps consuming the SAME SSE connection (nothing is re-sent); when it
 * ends, the job's output is built from every event it saw. `/fg` removes the
 * job again via takeStreamJob(), so a stream that finishes in the foreground
 * never reports as a background completion.
 */
export declare function adoptStreamJob(pump: StreamPump, label: string, abortController: AbortController | null, prompt?: string): Job;
/** Most recent running job that can be brought to the foreground, if any. */
export declare function latestStreamJobId(): number | null;
/**
 * `/fg <id>`: detach a suspended chat from the job table and hand its pump and
 * abort controller back to the caller, which re-attaches a renderer.
 */
export declare function takeStreamJob(id: number): {
    pump: StreamPump;
    abortController: AbortController | null;
    label: string;
    prompt: string;
} | string;
export declare function launchForgeJob(client: GenesisClient, task: string, opts?: {
    agent?: string;
    effort?: number;
}): Job;
export declare function launchSwarmJob(client: GenesisClient, task: string, mode?: string): Job;
/**
 * Run an arbitrary async function as a background job.
 * Replaces console.log within the function scope to capture output.
 *
 * WARNING: This uses global console.log replacement, so only ONE
 * command job should run at a time. For concurrent background work,
 * use the specific launchers (chat, forge, swarm) instead.
 */
export declare function launchCommandJob(label: string, fn: () => Promise<void>): Job;
/**
 * Resolve an ID or prefix (case-insensitive) against a list of expeditions.
 * Matches IDs that start with the query (first 8 chars is typical).
 * Returns the full ID or null if not found / ambiguous.
 */
export declare function resolveServerJobId(query: string, expeditions: ServerExpedition[]): string | null;
/**
 * Format a line for a server job (expedition) in the jobs list.
 * Parallel to formatJobLine for client-local jobs.
 */
export declare function formatServerJobLine(exp: ServerExpedition): string;
export declare function formatJobLine(job: Job): string;
export declare function formatJobOutput(job: Job): string;
export {};
