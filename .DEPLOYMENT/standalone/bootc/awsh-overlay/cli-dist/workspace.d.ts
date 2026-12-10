/**
 * Workspace management — project registry, switching, and context loading.
 *
 * Stores registered projects in ~/.aither/projects.json and the active project
 * in ~/.aither/shell.yaml (activeProject, projectPath).
 *
 * On project switch, loads context files and updates env vars for downstream
 * Genesis calls to pick up the project scope.
 */
import type { ShellConfig } from './config.js';
import { type LoadedContexts } from './context-loader.js';
/** Persistent project registry stored in ~/.aither/projects.json. */
export interface ProjectRegistry {
    projects: Array<{
        name: string;
        path: string;
        lastAccessed?: number;
    }>;
}
/** In-memory active workspace state. */
export interface ActiveWorkspace {
    project?: string;
    path?: string;
    context?: LoadedContexts;
}
/**
 * Save a key-value pair to ~/.aither/shell.yaml (matches repl.ts implementation).
 */
export declare function saveConfigKey(key: string, value: string): void;
/**
 * Register a new project or update its path.
 */
export declare function addProject(name: string, path: string): void;
/**
 * List registered projects.
 */
export declare function listProjects(): void;
/**
 * Switch to a project (load context, set env vars, persist).
 * @param nameOrPath Project name from registry, or an absolute path
 */
export declare function switchProject(nameOrPath: string): void;
/**
 * Get the active workspace state.
 */
export declare function getActiveWorkspace(): ActiveWorkspace;
/**
 * Initialize workspace from config (called at REPL startup).
 */
export declare function initializeWorkspace(config: ShellConfig): void;
/**
 * Remove a project from the registry.
 */
export declare function removeProject(name: string): void;
/**
 * Interactive directory browser for workspace selection.
 * Allows arrow-key navigation through the directory tree.
 * Returns the selected directory path, or null if cancelled.
 */
export declare function pickDirectory(startPath?: string): Promise<string | null>;
