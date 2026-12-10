/**
 * Context views — see and search agent memory, and pick files to hand the agent,
 * without leaving the terminal (owner 2026-10-21: "stop having to use windows file
 * explorer to drag and drop context to my agents").
 *
 *   /mem <query>     awm recall, rendered in the viewer
 *   /files [N]       newest N files in ~/Downloads (or AITHER_FILES_DIR), numbered
 *   /attach 1 3      queue those entries; the next message carries their paths
 *   /attach clear    drop the queue
 *   /graph <q>       awgraph query (code/knowledge graph)
 *   /strata <q>      the mesh file index (/api/v1/storage/files/search): files on every machine
 *   /nexus <q>       platform memory via Genesis /external/memory/recall (Spirit, Nexus, graph)
 *   /share <path>    awshare publish (a lone file is staged into a folder first)
 *   /seal <folder>   awseal sign
 *   /git             awgit status
 *
 * Pure render + parse functions following the storage-view.ts seam: the caller does
 * the I/O (readdir, the awm subprocess) and hands the result in, so this stays
 * testable with no filesystem and no awm installed.
 */
export type ContextCommand = {
    kind: 'mem';
    query: string;
} | {
    kind: 'files';
    count: number;
} | {
    kind: 'attach';
    indexes: number[];
} | {
    kind: 'attach-clear';
} | {
    kind: 'attach-list';
} | {
    kind: 'graph';
    query: string;
} | {
    kind: 'strata';
    query: string;
} | {
    kind: 'nexus';
    query: string;
} | {
    kind: 'share';
    path: string;
} | {
    kind: 'seal';
    path: string;
} | {
    kind: 'git';
} | {
    kind: 'usage';
    message: string;
};
/** Every slash-command name the context views own (runCommand dispatches on this). */
export declare const CONTEXT_COMMANDS: readonly string[];
export declare const FILES_DEFAULT = 15;
export declare const FILES_MAX = 200;
/** Parse the argument string of /mem, /files or /attach. */
export declare function parseContextCommand(name: string, args: string): ContextCommand | null;
/** The outcome of one brick subprocess (awgraph, awshare, awseal, awgit). */
export interface ToolRun {
    ok: boolean;
    /** argv[0], shown in the header and in the not-installed line. */
    tool: string;
    stdout?: string;
    stderr?: string;
    /** Set when the process failed. */
    error?: string;
    /** ENOENT: the brick is not on PATH. */
    notInstalled?: boolean;
}
/** Render a brick run. A missing tool is ONE plain line, never a fake result. */
export declare function buildToolPanel(title: string, run: ToolRun, width: number): string[];
export interface StrataHit {
    node: string;
    path: string;
    bytes?: number;
    size?: number;
}
export interface StrataResult {
    ok: boolean;
    query: string;
    items?: StrataHit[];
    partial?: boolean;
    error?: string;
}
export declare function buildStrataPanel(res: StrataResult, width: number): string[];
export interface NexusMemory {
    content?: string;
    text?: string;
    memory?: string;
    score?: number;
    tier?: string;
    source?: string;
}
export interface NexusResult {
    ok: boolean;
    query: string;
    memories?: NexusMemory[];
    error?: string;
}
export declare function buildNexusPanel(res: NexusResult, width: number): string[];
export interface FileEntry {
    path: string;
    name: string;
    size: number;
    mtimeMs: number;
}
/** Newest first, ties broken by name so the numbering is stable. */
export declare function newestFirst(entries: FileEntry[], count: number): FileEntry[];
export declare function buildFilesPanel(dir: string, entries: FileEntry[], width: number, attached: readonly string[], now?: number): string[];
export interface MemResult {
    ok: boolean;
    query: string;
    lines?: string[];
    error?: string;
}
export declare function buildMemPanel(res: MemResult, width: number): string[];
/** Text prepended to the next message so the agent opens the files itself. */
export declare function attachmentPreamble(paths: readonly string[]): string;
