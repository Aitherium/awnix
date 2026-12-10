export declare function crc32(data: Uint8Array): number;
export interface PngImage {
    width: number;
    height: number;
    rgba: Uint8Array;
}
/**
 * Decode an 8-bit non-interlaced PNG buffer into RGBA pixels.
 * Supports color types: 0 (grey), 2 (RGB), 3 (palette), 4 (grey+alpha), 6 (RGBA).
 * Throws on invalid signatures, CRC mismatches, interlaced, or non-8-bit PNGs.
 */
export declare function decodePng(buf: Buffer): PngImage;
/** Encode an RGBA PngImage back to a valid 8-bit RGBA PNG buffer (zero deps). */
export declare function encodePng(img: PngImage): Buffer;
export type PortraitCropMode = 'bust' | 'full';
export interface CropRect {
    x: number;
    y: number;
    width: number;
    height: number;
}
/**
 * Compute a smart bust crop around the character's head & shoulders when the source
 * is a tall full-body portrait (height > width * 1.25). Finds the opaque alpha bounds
 * first so transparent headroom is trimmed and the face fills the terminal pane cleanly.
 * Pure — never mutates the input image.
 */
export declare function computePortraitCrop(img: PngImage, mode?: PortraitCropMode): CropRect;
/**
 * Area-averaged (box-filter) resample of a crop rectangle into target (outW x outH) RGBA.
 * Uses premultiplied alpha averaging so edges around transparent hair/silhouettes never
 * pick up dark-fringe halos or single-pixel sparkle artifacts.
 */
export declare function resampleRgba(img: PngImage, outW: number, outH: number, crop?: CropRect): PngImage;
export interface RenderHalfBlockOpts {
    aspectRatio?: number;
    maxRows?: number;
    crop?: PortraitCropMode;
}
/**
 * Render RGBA image as terminal cells using area-averaged half-blocks.
 * Each cell shows 2 vertical pixels: top (fg) and bottom (bg).
 * Downscales cleanly to fit `cols` columns; fully transparent pixels (alpha < 16)
 * become spaces or half-transparent upper/lower blocks.
 */
export declare function renderHalfBlock(rgba: Uint8Array, width: number, height: number, cols: number, opts?: RenderHalfBlockOpts): string[];
export interface PortraitDir {
    has(emotion: string): boolean;
    get(emotion: string, variant?: string): Buffer | null;
}
export declare function loadPortraitDir(dir: string): PortraitDir;
export declare function framePathFor(dir: string, emotion: string, variant?: string): string;
export interface RenderPortraitOpts {
    cols: number;
    maxRows?: number;
    blink?: boolean;
    mouthFrame?: number;
    crop?: PortraitCropMode;
}
/**
 * Render a portrait for a given emotion, falling back through variants and finally to 'neutral'.
 * Returns null if no art exists at all; the caller uses ASCII avatar as fallback.
 */
export declare function renderPortrait(dir: string, emotion: string, opts: RenderPortraitOpts): string[] | null;
/** Decode + render a single PNG file to truecolor half-block lines. Null on failure. */
export declare function renderPngFile(path: string, cols: number, opts?: {
    maxRows?: number;
    crop?: PortraitCropMode;
}): string[] | null;
