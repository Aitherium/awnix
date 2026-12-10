/**
 * Storage cockpit view — read-only observation of node freshness from the
 * awstorage inventory plane (Genesis `/api/v1/storage/nodes`).
 *
 * Pure render function following the TUI view seam used by sessions-view.ts:
 * (snapshot, width) → string[]. No fetch, no client — the caller resolves the
 * snapshot (or its absence) and hands it in, so this stays testable without a
 * live Genesis.
 */
export interface StorageNodeRow {
    node_id: string;
    bytes?: number;
    latest?: string | null;
    age_seconds?: number | null;
    is_stale?: boolean;
}
export interface StoragePanelSnapshot {
    /** false when Genesis could not be reached or answered non-2xx — the
     *  degraded arm this view exists to render honestly rather than as a
     *  silent empty table (security-review-patterns.md #5). */
    reachable: boolean;
    error?: string;
    nodes: StorageNodeRow[];
    total_bytes?: number;
}
/**
 * Pure render function: build the storage cockpit panel.
 *
 * Returns pre-colored, width-bounded lines. `reachable: false` renders the
 * degraded arm ("storage unavailable …") instead of pretending the node list
 * is complete — an unreachable Genesis must never look identical to "no
 * storage nodes have reported yet".
 */
export declare function buildStoragePanel(snapshot: StoragePanelSnapshot, width: number): string[];
