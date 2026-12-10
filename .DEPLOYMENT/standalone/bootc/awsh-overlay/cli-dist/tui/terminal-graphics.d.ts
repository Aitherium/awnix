import { type PngImage, type PortraitCropMode } from './portrait.js';
export type GraphicsProtocol = 'kitty' | 'iterm2' | 'sixel' | 'halfblock';
export type ProtocolPreference = 'auto' | GraphicsProtocol;
export declare const GRAPHICS_PROTOCOLS: readonly ProtocolPreference[];
export interface ProtocolDetection {
    protocol: GraphicsProtocol;
    reason: string;
    explicit: boolean;
}
/**
 * Pure: detect the best native terminal graphics protocol for `env`.
 * Inside tmux/screen without passthrough, safely degrades to `halfblock` so escape
 * sequences never corrupt the multiplexer.
 */
export declare function detectGraphicsProtocol(env?: NodeJS.ProcessEnv, preferred?: ProtocolPreference | string): ProtocolDetection;
export interface KittyEncodeOpts {
    cols: number;
    rows: number;
    imageId?: number;
    placementId?: number;
    /** Keep cursor stationary (C=1) so docked TUI positioning never shifts. */
    noCursorMove?: boolean;
}
/**
 * Encode a PNG buffer as Kitty Graphics Protocol APC chunks (`\x1b_G...;\x1b\\`).
 * Uses `q=2` (suppress terminal ack noise so stdin/readline/blessed never receives
 * stray escape responses) and optional fixed `i=<imageId>` for flicker-free animation.
 */
export declare function encodeKittyPng(pngBuf: Buffer, opts: KittyEncodeOpts): string;
/** Delete a previously placed Kitty image by id (used when hiding/detaching avatar pane). */
export declare function clearKittyImage(imageId: number): string;
export declare function encodeITerm2Png(pngBuf: Buffer, cols: number, rows: number): string;
/**
 * Quantize RGBA pixels to a crisp 216-color RGB cube (6x6x6) + 16 greyscale ramp
 * (232 colors total, fitting comfortably inside the 256-register Sixel spec)
 * and RLE-encode into a compact Sixel byte stream (`\x1bPq...\x1b\\`).
 *
 * Transparent pixels (alpha < 32) are skipped so the terminal background shows through!
 */
export declare function encodeSixelRgba(img: PngImage): string;
export interface RenderedAvatarFrame {
    protocol: GraphicsProtocol;
    cols: number;
    rows: number;
    /** Half-block ANSI lines (always populated as universal fallback / metrics). */
    lines: string[];
    /** Native escape payload (Kitty APC / iTerm2 OSC / Sixel DCS), null for halfblock. */
    nativePayload: string | null;
}
export interface RenderAvatarFrameOpts {
    cols: number;
    maxRows?: number;
    crop?: PortraitCropMode;
    protocol?: GraphicsProtocol;
    imageId?: number;
    noCursorMove?: boolean;
}
/**
 * Decode a PNG file and render it for `opts.protocol` (default halfblock).
 * Returns BOTH half-block lines and (for Kitty/iTerm2/Sixel) the native escape payload
 * sized to the exact same cell geometry `(cols, rows)`.
 */
export declare function renderAvatarFile(filePath: string, opts: RenderAvatarFrameOpts): RenderedAvatarFrame | null;
export declare function renderAvatarImage(decoded: PngImage, opts: RenderAvatarFrameOpts): RenderedAvatarFrame;
/**
 * Candidate roots containing `<name>-portrait/` directories, in precedence order:
 *   1. `~/.aither/avatars`          (user-installed / awdesk-exported custom avatars)
 *   2. `<pkg>/assets`               (full-res dev monorepo assets when present)
 *   3. `<pkg>/assets-bundled`       (compact bundled portraits shipped inside npm package)
 */
export declare function avatarAssetRoots(home?: string): string[];
/** Resolve `<name>-portrait` across all avatar roots, or null if none exists. */
export declare function resolveAvatarDir(name: string, roots?: readonly string[]): string | null;
/** Deduplicated sorted list of all available character avatar names across all roots. */
export declare function listAvailableAvatars(roots?: readonly string[]): string[];
/**
 * Pick the best PNG file path for `(dir, emotion)` — checking:
 *   `<dir>/<emotion>/frame_00.png` → `<dir>/<emotion>.png` → `<dir>/idle/frame_00.png` → `<dir>/neutral.png`.
 */
export declare function pickAvatarStillPath(dir: string, emotion?: string): string | null;
