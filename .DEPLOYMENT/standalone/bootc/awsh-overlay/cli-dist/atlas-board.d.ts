/**
 * Atlas' program-manager board in the terminal: `aither -c board`.
 *
 * One source for every surface: the gateway MCP tool `atlas_board`, which reads
 * Genesis `GET /atlas/issues/board` (platform-gated). The desk Deck, Veil Mission
 * Control and the Discord pin all show the same snapshot, so this module only
 * fetches and formats -- it never recomputes stages.
 */
/** One row of `issue_board.rows_for`: `pr` is the PR URL ("" when none). */
export interface AtlasBoardRow {
    number: number;
    stage?: string;
    title?: string;
    detail?: string;
    age_s?: number;
    pr?: string | null;
    thread?: string | null;
    thread_url?: string | null;
    [key: string]: unknown;
}
export interface AtlasBoard {
    counts?: Record<string, number>;
    rows?: AtlasBoardRow[];
    metrics?: Record<string, unknown>;
    text?: string;
    /** epoch seconds */
    updated_at?: number | null;
    error?: string;
}
/** Call the tool and normalise the answer to an AtlasBoard (never throws). */
export declare function fetchAtlasBoard(invoke: (tool: string, params: Record<string, unknown>) => Promise<unknown>): Promise<AtlasBoard>;
/** 3h / 2d / 45m -- the same coarse age the Discord board prints. */
export declare function formatAge(seconds: number | undefined): string;
/** "demiurge 2 · lyra 1 · owner 3" in a stable order (largest first, then name). */
export declare function formatCounts(counts: Record<string, number> | undefined): string;
/**
 * Plain-text lines for the board. `full` prints the server-rendered board text
 * (identical to the Discord pin); otherwise just counts + updated_at.
 */
export declare function formatAtlasBoard(board: AtlasBoard, opts?: {
    full?: boolean;
}): string[];
