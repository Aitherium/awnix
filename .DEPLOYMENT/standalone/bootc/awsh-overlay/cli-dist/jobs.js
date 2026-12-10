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
import chalk from 'chalk';
import { stripFenceDelimiters } from './tui/chat-formatter.js';
let nextJobId = 1;
const jobs = new Map();
let onJobDone = null;
/** Register a callback that fires when any background job completes. */
export function setJobNotifier(fn) {
    onJobDone = fn;
}
/** Get all jobs (most recent first). */
export function listJobs() {
    return [...jobs.values()].reverse();
}
/** Get a single job by ID. */
export function getJob(id) {
    return jobs.get(id);
}
/** Get count of currently running jobs. */
export function runningCount() {
    let count = 0;
    for (const j of jobs.values()) {
        if (j.status === 'running')
            count++;
    }
    return count;
}
/** Cancel a running job. */
export function cancelJob(id) {
    const job = jobs.get(id);
    if (!job || job.status !== 'running')
        return false;
    if (job.abortController) {
        job.abortController.abort();
    }
    job.status = 'cancelled';
    job.finishedAt = new Date();
    return true;
}
/** Prune completed/failed/cancelled jobs older than `maxAge` ms (default 30 min). */
export function pruneJobs(maxAge = 30 * 60 * 1000) {
    const now = Date.now();
    let pruned = 0;
    for (const [id, job] of jobs) {
        if (job.status !== 'running' && job.finishedAt && now - job.finishedAt.getTime() > maxAge) {
            jobs.delete(id);
            pruned++;
        }
    }
    return pruned;
}
/* ── Job creation helpers ──────────────────────────────────── */
function createJob(kind, label) {
    const job = {
        id: nextJobId++,
        kind,
        label,
        status: 'running',
        startedAt: new Date(),
        finishedAt: null,
        output: [],
        error: null,
        abortController: new AbortController(),
    };
    jobs.set(job.id, job);
    return job;
}
function finishJob(job, status, error) {
    job.status = status;
    job.finishedAt = new Date();
    job.error = error || null;
    job.abortController = null;
    onJobDone?.(job);
}
/* ── Silent SSE content extractor ─────────────────────────── */
/**
 * Extract the final text content from an SSE event stream without
 * writing ANYTHING to stdout. No spinners, no progress — just data.
 */
function extractContentFromEvent(event) {
    switch (event.type) {
        case 'token':
            return event.data.t || null;
        case 'message':
        case 'answer':
        case 'final_answer':
            return event.data.response || event.data.answer || event.data.content || null;
        case 'partial':
            return event.data.content || event.data.text || null;
        case 'done':
        case 'complete':
            return event.data.content || null;
        default:
            return null;
    }
}
/**
 * Extract metadata/trace info from SSE events for the job log.
 */
function extractTraceFromEvent(event) {
    switch (event.type) {
        case 'thinking': {
            const thought = event.data.thought || event.data.content || event.data.phase || '';
            const clean = thought.replace(/<\/?think(?:ing)?>/g, '').trim();
            if (clean.length > 10)
                return `[think] ${clean.slice(0, 200)}`;
            return null;
        }
        case 'tool_call': {
            const tools = event.data.tools || event.data.tool_calls || [];
            const names = tools.map((t) => t.name || t.function?.name || 'tool');
            return names.length ? `[tools] ${names.join(', ')}` : null;
        }
        case 'tool_result': {
            const results = event.data.results || [];
            const summary = results.map((r) => {
                const icon = r.success !== false ? '+' : 'x';
                return `${icon}${r.tool || 'tool'}`;
            });
            return summary.length ? `[result] ${summary.join(', ')}` : null;
        }
        case 'plan_ready':
            return event.data.summary ? `[plan] ${event.data.summary}` : null;
        case 'error':
            return `[error] ${event.data.error || 'unknown'}`;
        case 'classify': {
            const intent = event.data.intent?.type || '?';
            const effort = event.data.effort?.level || '?';
            return `[classify] intent=${intent} effort=${effort}`;
        }
        case 'classify_update': {
            const uIntent = event.data.intent?.type || '?';
            const uEffort = event.data.effort?.level || '?';
            const uReason = event.data.reason || 'context';
            return `[classify_update] intent=${uIntent} effort=${uEffort} reason=${uReason}`;
        }
        default:
            return null;
    }
}
/* ── Background chat ───────────────────────────────────────── */
/**
 * Launch a streaming chat in the background.
 * Returns the job immediately; the stream runs asynchronously.
 *
 * Consumes the SSE stream silently — no stdout writes, no spinners.
 * Content and trace info are collected into job.output[].
 */
export function launchChatJob(client, message, opts = {}) {
    const label = opts.label || `Chat: ${message.slice(0, 50)}${message.length > 50 ? '...' : ''}`;
    const job = createJob('chat', label);
    const run = async () => {
        const contentParts = [];
        let fullAnswer = '';
        // Each background chat gets its own session ID so concurrent jobs
        // don't clobber each other's context on Genesis.
        const bgSessionId = `${opts.sessionId || 'shell'}-bg-${job.id}-${Date.now().toString(36)}`;
        try {
            const stream = client.streamChat(message, {
                ...opts,
                sessionId: bgSessionId,
                priority: 'background',
                signal: job.abortController.signal,
            });
            for await (const event of stream) {
                // Collect content tokens
                const content = extractContentFromEvent(event);
                if (content) {
                    // Token events are incremental, answer/message events are full text
                    if (event.type === 'token') {
                        contentParts.push(content);
                    }
                    else {
                        fullAnswer = content;
                    }
                }
                // Collect trace info for the job log
                const trace = extractTraceFromEvent(event);
                if (trace) {
                    job.output.push(trace);
                }
                // Extract metadata from done/complete
                if (event.type === 'done' || event.type === 'complete') {
                    const meta = [];
                    if (event.data.model || event.data.model_used)
                        meta.push(event.data.model || event.data.model_used);
                    if (event.data.duration_ms || event.data.elapsed_ms) {
                        meta.push(`${Math.round(event.data.duration_ms || event.data.elapsed_ms)}ms`);
                    }
                    if (event.data.turns_completed)
                        meta.push(`${event.data.turns_completed} turns`);
                    if (meta.length) {
                        job.output.push(`[meta] ${meta.join(' | ')}`);
                    }
                }
            }
            // Use full answer if available, otherwise join tokens
            const finalContent = fullAnswer || contentParts.join('');
            if (finalContent) {
                job.output.push('---'); // separator between trace and content
                job.output.push(finalContent);
            }
            finishJob(job, 'completed');
        }
        catch (err) {
            if (err.name === 'AbortError') {
                const partial = fullAnswer || contentParts.join('');
                if (partial) {
                    job.output.push('---');
                    job.output.push(partial);
                    job.output.push('(cancelled — partial output above)');
                }
                finishJob(job, 'cancelled');
            }
            else {
                finishJob(job, 'failed', err.message);
            }
        }
    };
    run().catch((err) => {
        finishJob(job, 'failed', err.message);
    });
    return job;
}
/* ── Suspended foreground chat (Ctrl+Z / /fg) ──────────────── */
/**
 * Adopt a foreground chat stream that the user suspended with Ctrl+Z. The
 * pump keeps consuming the SAME SSE connection (nothing is re-sent); when it
 * ends, the job's output is built from every event it saw. `/fg` removes the
 * job again via takeStreamJob(), so a stream that finishes in the foreground
 * never reports as a background completion.
 */
export function adoptStreamJob(pump, label, abortController, prompt) {
    const job = createJob('chat', label);
    job.abortController = abortController;
    job.pump = pump;
    job.prompt = prompt ?? label;
    pump.finished.then(() => {
        // Taken back to the foreground (or already cancelled): not ours to finish.
        if (jobs.get(job.id) !== job || job.pump !== pump || job.status !== 'running')
            return;
        const contentParts = [];
        let fullAnswer = '';
        for (const event of pump.events) {
            const content = extractContentFromEvent(event);
            if (content) {
                if (event.type === 'token')
                    contentParts.push(content);
                else
                    fullAnswer = content;
            }
            const trace = extractTraceFromEvent(event);
            if (trace)
                job.output.push(trace);
        }
        const finalContent = fullAnswer || contentParts.join('');
        if (finalContent) {
            job.output.push('---');
            job.output.push(finalContent);
        }
        job.pump = null;
        const err = pump.error;
        if (!err)
            finishJob(job, 'completed');
        else if (err?.name === 'AbortError')
            finishJob(job, 'cancelled');
        else
            finishJob(job, 'failed', err?.message || String(err));
    });
    return job;
}
/** Most recent running job that can be brought to the foreground, if any. */
export function latestStreamJobId() {
    for (const job of listJobs()) {
        if (job.status === 'running' && job.pump)
            return job.id;
    }
    return null;
}
/**
 * `/fg <id>`: detach a suspended chat from the job table and hand its pump and
 * abort controller back to the caller, which re-attaches a renderer.
 */
export function takeStreamJob(id) {
    const job = jobs.get(id);
    if (!job)
        return `No job #${id}.`;
    if (!job.pump)
        return `Job #${id} is not a suspended chat (only Ctrl+Z'd chats can be foregrounded).`;
    if (job.status !== 'running')
        return `Job #${id} already ${job.status} -- /jobs ${id} shows its output.`;
    const out = { pump: job.pump, abortController: job.abortController, label: job.label, prompt: job.prompt ?? job.label };
    job.pump = null;
    jobs.delete(id);
    return out;
}
/* ── Background forge ──────────────────────────────────────── */
export function launchForgeJob(client, task, opts = {}) {
    const label = opts.agent
        ? `Forge @${opts.agent}: ${task.slice(0, 40)}...`
        : `Forge: ${task.slice(0, 50)}...`;
    const job = createJob('forge', label);
    const run = async () => {
        try {
            const result = await client.forgeDispatch(task, opts);
            if (result?.error) {
                job.output.push(result.error);
                finishJob(job, 'failed', result.error);
            }
            else {
                const output = result?.response || result?.result || result?.output;
                job.output.push(output || JSON.stringify(result, null, 2));
                finishJob(job, 'completed');
            }
        }
        catch (err) {
            finishJob(job, 'failed', err.message);
        }
    };
    run().catch((err) => finishJob(job, 'failed', err.message));
    return job;
}
/* ── Background swarm ──────────────────────────────────────── */
export function launchSwarmJob(client, task, mode = 'llm') {
    const label = `Swarm (${mode}): ${task.slice(0, 40)}...`;
    const job = createJob('swarm', label);
    const run = async () => {
        try {
            const result = await client.post('/swarm/code/sync', { problem: task, mode });
            if (result?.error) {
                job.output.push(result.error);
                finishJob(job, 'failed', result.error);
            }
            else {
                const output = result?.result || result?.plan || result?.response;
                job.output.push(typeof output === 'string' ? output : JSON.stringify(output, null, 2));
                finishJob(job, 'completed');
            }
        }
        catch (err) {
            finishJob(job, 'failed', err.message);
        }
    };
    run().catch((err) => finishJob(job, 'failed', err.message));
    return job;
}
/* ── Background command ────────────────────────────────────── */
/**
 * Run an arbitrary async function as a background job.
 * Replaces console.log within the function scope to capture output.
 *
 * WARNING: This uses global console.log replacement, so only ONE
 * command job should run at a time. For concurrent background work,
 * use the specific launchers (chat, forge, swarm) instead.
 */
export function launchCommandJob(label, fn) {
    const job = createJob('command', label);
    const run = async () => {
        const origLog = console.log;
        const origError = console.error;
        const origWarn = console.warn;
        const origWrite = process.stdout.write;
        const capture = (...args) => {
            const line = args.map(a => typeof a === 'string' ? a : JSON.stringify(a)).join(' ');
            job.output.push(line);
        };
        const captureWrite = (chunk) => {
            const text = typeof chunk === 'string' ? chunk : chunk.toString();
            if (text.trim())
                job.output.push(text);
            return true;
        };
        // Replace all output channels
        console.log = capture;
        console.error = capture;
        console.warn = capture;
        process.stdout.write = captureWrite;
        try {
            await fn();
            finishJob(job, 'completed');
        }
        catch (err) {
            finishJob(job, 'failed', err.message);
        }
        finally {
            // Always restore — even if the fn throws
            console.log = origLog;
            console.error = origError;
            console.warn = origWarn;
            process.stdout.write = origWrite;
        }
    };
    run().catch((err) => {
        finishJob(job, 'failed', err.message);
    });
    return job;
}
/* ── Server job helpers ────────────────────────────────────── */
/**
 * Resolve an ID or prefix (case-insensitive) against a list of expeditions.
 * Matches IDs that start with the query (first 8 chars is typical).
 * Returns the full ID or null if not found / ambiguous.
 */
export function resolveServerJobId(query, expeditions) {
    if (!query)
        return null;
    const lower = query.toLowerCase();
    // Exact match
    for (const e of expeditions) {
        if (e.id.toLowerCase() === lower)
            return e.id;
    }
    // Prefix match (case-insensitive)
    const hits = expeditions.filter(e => e.id.toLowerCase().startsWith(lower));
    if (hits.length === 1)
        return hits[0].id;
    if (hits.length > 1)
        return null; // ambiguous
    return null;
}
/**
 * Format a line for a server job (expedition) in the jobs list.
 * Parallel to formatJobLine for client-local jobs.
 */
export function formatServerJobLine(exp) {
    const statusIcon = {
        running: chalk.blue('⏱'),
        completed: chalk.green('✓'),
        failed: chalk.red('✗'),
        paused: chalk.yellow('⏸'),
    };
    const icon = statusIcon[exp.status] || '?';
    const id = chalk.bold(exp.id.slice(0, 8));
    const status = exp.status === 'completed'
        ? chalk.green(exp.status)
        : exp.status === 'failed'
            ? chalk.red(exp.status)
            : exp.status === 'running'
                ? chalk.blue(exp.status)
                : chalk.yellow(exp.status);
    const title = (exp.title || '').slice(0, 40);
    return `  ${icon} ${id} ${status} ${chalk.dim('expedition')} ${title}`;
}
/* ── Formatting helpers ────────────────────────────────────── */
export function formatJobLine(job) {
    const icons = {
        running: chalk.blue('\u25B6'),
        completed: chalk.green('\u2713'),
        failed: chalk.red('\u2717'),
        cancelled: chalk.yellow('\u2015'),
    };
    const icon = icons[job.status];
    const id = chalk.bold(`#${job.id}`);
    const elapsed = formatElapsed(job);
    const status = job.status === 'running'
        ? chalk.blue(job.status)
        : job.status === 'completed'
            ? chalk.green(job.status)
            : job.status === 'failed'
                ? chalk.red(job.status)
                : chalk.yellow(job.status);
    return `  ${icon} ${id} ${status} ${chalk.dim(elapsed)} ${job.label}`;
}
function formatElapsed(job) {
    const end = job.finishedAt || new Date();
    const ms = end.getTime() - job.startedAt.getTime();
    if (ms < 1000)
        return `${ms}ms`;
    if (ms < 60_000)
        return `${(ms / 1000).toFixed(1)}s`;
    return `${Math.floor(ms / 60_000)}m${Math.round((ms % 60_000) / 1000)}s`;
}
export function formatJobOutput(job) {
    const lines = [];
    lines.push(chalk.bold(`\n  Job #${job.id}: ${job.label}`));
    lines.push(chalk.dim(`  Status: ${job.status} | Started: ${job.startedAt.toLocaleTimeString()}`));
    if (job.finishedAt) {
        lines.push(chalk.dim(`  Finished: ${job.finishedAt.toLocaleTimeString()} (${formatElapsed(job)})`));
    }
    if (job.error) {
        lines.push(chalk.red(`  Error: ${job.error}`));
    }
    if (job.output.length > 0) {
        lines.push('');
        // A job whose output carries a fenced block is the common case (`/jobs`
        // after a command-generating turn), and the delimiters are not output --
        // they are markdown the model wrote for a renderer this path does not have.
        // Drop them wherever they sit, keep every other line verbatim.
        const outputLines = stripFenceDelimiters(job.output.join('\n')).split('\n');
        for (const line of outputLines) {
            lines.push(`  ${line}`);
        }
    }
    else if (job.status === 'running') {
        lines.push(chalk.dim('  (no output yet)'));
    }
    lines.push('');
    return lines.join('\n');
}
