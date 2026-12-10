/**
 * Genesis client wrapper for `awsh storage` — the awstorage inventory control
 * plane (AitherOS/packages/awstorage, `routers/storage.py`,
 * `.AITHEROS/AWSTORAGE-DESIGN.md`).
 *
 * Every read here is a thin GET against `/api/v1/storage/*` through
 * `GenesisClient.getDetailed` — never `.get()`, which collapses any error
 * (401, 403, 413, 503, unreachable) to `null`. That collapse is indistinguishable
 * from "no data yet", and this surface exists specifically so a caller can tell
 * the two apart (see the NOTE on listExpeditions() in client.ts, and
 * security-review-patterns.md #5 — an always-empty read reads as a working,
 * inert feature unless the failure is surfaced).
 *
 * There is deliberately no apply/approve function here. The router exposes no
 * approve or apply route (a human answers a decision card through
 * `/api/decisions`, never through this CLI) and this client does not invent one.
 * The one write, shareStoragePath(), only CREATES a proposal.
 */
import type { GenesisClient } from './client.js';
/** Default duplicate floor on every surface (contract A5): 1 MiB. */
export declare const DEFAULT_MIN_BYTES: number;
/** The first-run command the "not indexed" state shows (A5). */
export declare const FIRST_RUN_COMMAND = "awstorage files scan --all-volumes && awstorage push";
/**
 * The node id this machine speaks for, in `awstorage whoami` order: env
 * AWSTORAGE_NODE, then ~/.aither/node-id, then the hostname. Never throws.
 */
export declare function awstorageWhoami(deps?: {
    env?: Record<string, string | undefined>;
    readFile?: (p: string) => string;
    home?: () => string;
    host?: () => string;
}): {
    node: string;
    source: string;
};
/** Index state every search/dupes/tree answer carries (A5). */
export interface IndexState {
    indexed_roots?: {
        root: string;
    }[];
    stale?: boolean;
}
/** Which of the three distinct empty states an EMPTY answer is. A server that does
 *  not report index state reads as "no match", never "not indexed". */
export declare function emptyStateLine(data: IndexState | null | undefined, what: string): string;
export interface StorageResult<T = any> {
    ok: boolean;
    data?: T;
    /** The server's own message (HTTPException detail) — the real cause of a
     *  401/403/413/503, not a generic "request failed". */
    error?: string;
    /** 0 means the request never reached a server (network/timeout). */
    status?: number;
}
/**
 * Human-readable byte size — the ONE formatBytes for the storage surface
 * (nodes/inventory/diff/ledger tables and the TUI panel all import this
 * rather than each rolling their own).
 */
export declare function formatBytes(n: number | null | undefined): string;
export declare function getStorageNodes(client: GenesisClient): Promise<StorageResult>;
export interface InventoryOpts {
    node?: string;
    root?: string;
    snapshot?: number;
    cls?: string;
    refetchable?: boolean;
    top?: number;
}
export declare function getStorageInventory(client: GenesisClient, opts?: InventoryOpts): Promise<StorageResult>;
export interface DiffOpts {
    node: string;
    root: string;
    fromId?: number;
    toId?: number;
    minDelta?: number;
}
/** Genesis requires BOTH `node` and `root` for /diff (no default pair lookup
 *  without them) — callers must validate before calling this. */
export declare function getStorageDiff(client: GenesisClient, opts: DiffOpts): Promise<StorageResult>;
export interface ProposalsOpts {
    node?: string;
    /** Server default is "proposed"; pass "all" to see every status. */
    status?: string;
    limit?: number;
}
export declare function getStorageProposals(client: GenesisClient, opts?: ProposalsOpts): Promise<StorageResult>;
export interface LedgerOpts {
    node?: string;
    limit?: number;
}
export declare function getStorageLedger(client: GenesisClient, opts?: LedgerOpts): Promise<StorageResult>;
export declare function getStoragePolicy(client: GenesisClient): Promise<StorageResult>;
export interface FileHit {
    node: string;
    path: string;
    bytes: number;
    /** Pre-A5 servers sent `size`. */
    size?: number;
    mtime?: number | string | null;
    ext?: string | null;
    mime?: string | null;
    sha256?: string | null;
}
export interface FilesSearchOpts {
    q: string;
    node?: string;
    ext?: string;
    minBytes?: number;
    newerDays?: number;
    limit?: number;
    cursor?: string;
}
export declare function searchStorageFiles(client: GenesisClient, opts: FilesSearchOpts): Promise<StorageResult<IndexState & {
    items: FileHit[];
    next_cursor?: string | null;
    partial?: boolean;
}>>;
export interface DupeGroup {
    sha256: string;
    bytes: number;
    /** Pre-A5 servers sent `size`. */
    size?: number;
    count: number;
    wasted_bytes: number;
    /** What a proposal could actually reclaim -- the reclaimable figure (A5). */
    actionable_bytes?: number;
    paths: {
        node: string;
        path: string;
    }[];
    paths_truncated?: boolean;
}
export interface DupesOpts {
    node?: string;
    minBytes?: number;
    limit?: number;
}
export declare function getStorageDupes(client: GenesisClient, opts?: DupesOpts): Promise<StorageResult<IndexState & {
    groups: DupeGroup[];
    total_wasted_bytes?: number;
    next_cursor?: string | null;
}>>;
/** The caller's indexed nodes (A2) -- pick one of these, never guess. */
export declare function getStorageFileNodes(client: GenesisClient): Promise<StorageResult>;
/** Manage proposals, scope-filtered by Genesis (A7). */
export declare function getStorageManageProposals(client: GenesisClient, opts?: {
    node?: string;
    limit?: number;
}): Promise<StorageResult>;
export interface TreeChild {
    name: string;
    kind: string;
    bytes?: number;
    files?: number;
    newest_mtime?: number | string | null;
}
export interface TreeOpts {
    node?: string;
    path?: string;
    depth?: number;
}
export declare function getStorageTree(client: GenesisClient, opts?: TreeOpts): Promise<StorageResult<IndexState & {
    path: string;
    children: TreeChild[];
    truncated?: boolean;
    next_cursor?: string | null;
}>>;
export interface ShareOpts {
    node: string;
    path: string;
    seal?: boolean;
}
/**
 * Ask Genesis to share a NODE path. This does NOT publish anything by itself: the
 * server answers with a proposal id and raises its decision card, which a human
 * answers (A7: always card-gated; tenant nodes are 409 until card recipients land).
 * The body carries only what the contract names — the server resolves ownership
 * from the bearer. Workspace files are shared through aitherium.com/share.
 */
export declare function shareStoragePath(client: GenesisClient, opts: ShareOpts): Promise<StorageResult>;
export declare function getStorageShares(client: GenesisClient): Promise<StorageResult>;
export interface LocalScanResult {
    ok: boolean;
    snapshot?: any;
    error?: string;
}
/**
 * `awsh storage scan --local <root>` spawns the standalone `awstorage` CLI
 * scanner directly — the same brick node runners use, with no fleet involved.
 * Tries the installed console script first, falls back to the module form
 * (`python -m awstorage.cli`) for a dev checkout with no `[project.scripts]`
 * entry point installed yet.
 */
export declare function runLocalScan(root: string): Promise<LocalScanResult>;
