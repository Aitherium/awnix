/**
 * Interactive REPL — readline, streaming, history, Ctrl+C,
 * shell escape (!), interactive slash-command picker (/), agent routing (@).
 *
 * NON-BLOCKING: Long-running tasks (forge, swarm, agent chat with &) run
 * as background jobs. The REPL stays interactive — you can chat, queue more
 * tasks, or check job status while agents work.
 *
 * "/" on an empty line immediately launches a searchable command picker
 * (via @inquirer/prompts) WITHOUT pressing Enter. This is achieved by
 * monkey-patching readline's _ttyWrite to intercept before the character
 * is added to the line buffer.
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
export declare function startRepl(client: GenesisClient, config: ShellConfig): Promise<void>;
