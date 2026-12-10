import type { ToolDetail } from './event-schema.js';
export interface ToolResultViewerOpts {
    screen: any;
}
/**
 * Show a tool result in a centered overlay.
 * Resolves when the user closes it (Esc/q).
 */
export declare function showToolResultViewer(screen: any, tool: ToolDetail): Promise<void>;
