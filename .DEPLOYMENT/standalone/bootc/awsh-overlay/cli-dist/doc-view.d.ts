/**
 * doc-view.ts — Load a file and render it into lines for the in-TUI document
 * viewer (`/view <path>`): markdown gets the full terminal-markdown render,
 * code/text get a line-numbered gutter, and images render inline as half-blocks
 * (see image-preview.ts). The pure load/render logic lives here so it's testable
 * and so both the viewer overlay and a future `/edit` share one classifier.
 */
export type DocKind = 'markdown' | 'code' | 'text' | 'image' | 'binary' | 'missing';
export interface LoadedDoc {
    kind: DocKind;
    absPath: string;
    title: string;
    ext: string;
    sizeBytes: number;
    /** Raw text content (text/code/markdown only). */
    text?: string;
    /** Error/explanatory note for the header line. */
    note?: string;
}
/** Resolve a user-supplied path against cwd + the known AitherOS roots. */
export declare function resolveDocPath(input: string): string;
/** Load + classify a file. Never throws. */
export declare function loadDoc(input: string): LoadedDoc;
export interface ViewRender {
    lines: string[];
    /** When the doc is an image the viewer couldn't render inline (non-PNG), the
     *  caller should OS-open this path instead. */
    fallbackOpenPath?: string;
}
/**
 * Render a loaded doc into display lines for the viewer overlay, wrapped to
 * `width` columns. Markdown → terminal markdown; code/text → line-numbered;
 * image → inline half-blocks (PNG) or a note + OS-open fallback.
 */
export declare function renderDocLines(doc: LoadedDoc, width: number): ViewRender;
