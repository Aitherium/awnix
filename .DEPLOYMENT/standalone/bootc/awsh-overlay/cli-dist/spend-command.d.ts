/**
 * `/spend [24h|7d|30d]` and the status-bar `$X.XX/24h` segment — cloud LLM spend
 * (DeepSeek and kin) in the terminal.
 *
 * Source: the gateway MCP tool `cloud_spend {hours}` (MicroScheduler `/cloud/spend`
 * behind it), asked on the LOCAL gateway `127.0.0.1:8182/mcp` with the session
 * bearer `~/.aither/session-bearer` — the same pair the Claude Code statusline and
 * `adk spend` use. `AITHER_SPEND_MCP_URL` overrides the URL.
 *
 * The status bar never waits on the network: it reads `~/.aither/spend-cache.json`
 * (the file `tools/claude-backend/aither_spend_cache.py` writes, same shape) and, when
 * that is older than a minute, refreshes it in the background for the next paint.
 *
 * Never fake zeros: a failed or off-contract answer prints `spend unavailable: <why>`
 * and the bar shows nothing — a dollar figure is only ever one somebody measured.
 */
import { type McpCallResult } from './mcp-client.js';
export interface SpendModel {
    model: string;
    usd: number;
    prompt_tokens: number;
    completion_tokens: number;
    requests: number;
}
export interface SpendProvider {
    provider: string;
    usd: number;
    prompt_tokens: number;
    completion_tokens: number;
    requests: number;
    failed: number;
    models: SpendModel[];
}
export interface SpendSource {
    source: string;
    usd: number;
    requests: number;
    tokens: number;
}
export interface SpendBalance {
    available: boolean;
    total_balance: string | null;
    currency?: string | null;
    checked_at?: string | null;
    error?: string | null;
}
export interface SpendReport {
    window_hours: number;
    generated_at?: string;
    total_usd: number;
    unpriced_requests?: number;
    providers: SpendProvider[];
    top_sources?: SpendSource[];
    balance?: Record<string, SpendBalance>;
}
/** Shape of ~/.aither/spend-cache.json (shared with aither_spend_cache.py). */
export interface SpendCache {
    data: SpendReport | null;
    fetched_at: number | null;
    attempted_at: number | null;
    error: string | null;
}
export declare const SPEND_MCP_URL: string;
export declare const SPEND_CACHE_PATH: string;
export declare const REFRESH_EVERY_S = 60;
export declare function lowBalanceThreshold(): number;
/** The report when it carries the contract's load-bearing fields, else null. An error
 *  envelope or `{}` is NOT a zero-dollar day. */
export declare function validateSpend(data: unknown): SpendReport | null;
/** `24h` | `7d` | `30d` | `48` (hours) → hours; null for anything else. */
export declare function parseSpendWindow(arg: string): number | null;
export declare function windowLabel(hours: unknown): string;
export declare function deepseekBalance(data: SpendReport): number | null;
/** `$X.XX/24h`, plus `ds $B low` when the DeepSeek balance is under the threshold. */
export declare function formatSpendSegment(data: SpendReport, lowUsd?: number): string;
/** The full `/spend` report, plain text lines. */
export declare function formatSpendReport(data: SpendReport): string[];
export declare function readSpendCache(path?: string): SpendCache | null;
export declare function writeSpendCache(cache: SpendCache, path?: string): void;
/** Status-bar text from a cache: '' (hide) unless it holds measured numbers. */
export declare function segmentFromCache(cache: SpendCache | null, nowS?: number, lowUsd?: number): {
    text: string;
    low: boolean;
};
export declare function cacheNeedsRefresh(cache: SpendCache | null, nowS?: number): boolean;
export type SpendFetcher = (hours: number) => Promise<SpendReport>;
/** The JSON a tools/call result carries (structuredContent, else the text part). */
export declare function toolPayload(result: McpCallResult | null | undefined): unknown;
export declare function readBearer(): string;
/** Ask `cloud_spend` on the local gateway. Throws with a human reason on anything else. */
export declare const fetchSpend: SpendFetcher;
/** Fetch once and record the outcome; a failure keeps the last good numbers + their age. */
export declare function refreshSpendCache(fetch?: SpendFetcher, path?: string, nowS?: number): Promise<SpendCache>;
/** Status-bar segment: reads the cache NOW, kicks a background refresh when stale. */
export declare function spendBarSegment(fetch?: SpendFetcher, path?: string): {
    text: string;
    low: boolean;
};
export interface SpendDeps {
    fetch?: SpendFetcher;
    print?: (line: string) => void;
    cachePath?: string | null;
}
export declare function runSpendCommand(args: string[], deps?: SpendDeps): Promise<number>;
