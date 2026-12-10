/**
 * Agent Notebook interactive TUI for AitherShell CLI.
 *
 * Provides a proper interactive notebook experience in the terminal:
 *   /nb list           — Browse notebooks with status/effort/tags
 *   /nb open <id>      — Open interactive session (cell-by-cell execution)
 *   /nb run <id>       — Execute entire notebook (streaming output)
 *   /nb plan <prompt>  — Create notebook from natural language
 *   /nb create <name>  — Create empty notebook
 *   /nb templates      — List available templates
 *   /nb sessions       — List active sessions
 *
 * The interactive session (/nb open) renders cells with box-drawing
 * characters, colored output, and supports Shift+Enter / Enter to
 * execute cells one at a time.
 */
import type { GenesisClient } from './client.js';
import type { ShellConfig } from './config.js';
export declare function handleNotebook(client: GenesisClient, args: string, _config: ShellConfig): Promise<void>;
