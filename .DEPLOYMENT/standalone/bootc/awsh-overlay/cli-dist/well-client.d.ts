/**
 * Typed HTTP client for the harness daemon's ContextWell API.
 *
 * The well is an O(1) background-refreshed snapshot of ambient context: what
 * branch you're on, what files you've changed, who holds which files right now,
 * what agents are in flight. Instead of paying discovery cost on every turn,
 * the daemon computes it continuously and serves the last good snapshot instantly.
 *
 * Mirrors room-client.ts deliberately — same bearer resolution, same api() helper
 * shape, same "return a degraded result rather than throw" posture.
 */
export interface SourceStatus {
    [key: string]: string;
}
export interface RepoState {
    ok: boolean;
    branch?: string;
    head?: string;
    dirty_count?: number;
    dirty_sample?: string[];
    dirty_truncated?: boolean;
    recent_commits?: string[];
    reason?: string;
}
export interface LeaseInfo {
    lease_id: string;
    actor: string;
    target: string;
    expires_ts: string;
    reason: string;
}
export interface LeaseState {
    ok: boolean;
    count?: number;
    leases?: LeaseInfo[];
    expired_or_released?: number;
    unparsable?: number;
    checked_at?: number;
    reason?: string;
}
export interface RoomSnapshot {
    id: string;
    last_seq: number;
    pillars?: Record<string, number>;
}
export interface WellSnapshot {
    ready: boolean;
    reason?: string;
    tier: string;
    built_at?: number;
    age_seconds?: number;
    sources: SourceStatus;
    repo?: RepoState;
    repos?: Record<string, RepoState>;
    leases: LeaseState;
    your_leases?: LeaseInfo[];
    contended_by_others?: LeaseInfo[];
    rooms?: RoomSnapshot[];
    rendered?: string;
}
/**
 * Fetch the well snapshot — the ambient context for a working directory and actor.
 *
 * On network error or daemon unavailability, returns a degraded result with ok=false.
 * Never throws.
 */
export declare function fetchWellSnapshot(cwd?: string, actor?: string, render?: boolean): Promise<WellSnapshot>;
