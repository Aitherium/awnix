/**
 * image-preview.ts — Render raster images INLINE in the terminal as Unicode
 * half-blocks (▀) with 24-bit colour.
 *
 * Why half-blocks instead of sixel / iTerm2 / kitty graphics: those protocols
 * each work in only SOME terminals (sixel needs Windows Terminal ≥1.22, iTerm2's
 * OSC-1337 needs iTerm2/WezTerm, kitty needs kitty) and several need the image
 * re-encoded. The half-block trick — print '▀' with the FOREGROUND set to the top
 * pixel and the BACKGROUND to the bottom pixel, so one character cell shows TWO
 * vertical pixels — works in EVERY 24-bit-colour terminal, including the Windows
 * Terminal the fleet runs on. Decoding uses node's built-in zlib (no new deps),
 * so PNG (the format ComfyUI/AitherCanvas emit) renders for real; other formats
 * fall back to the OS viewer at the call site.
 */
export interface DecodedImage {
    width: number;
    height: number;
    /** RGBA, 4 bytes per pixel, row-major. */
    rgba: Uint8Array;
}
/**
 * Minimal PNG decoder — enough for the 8-bit images the fleet produces:
 * colour types 0 (grey), 2 (RGB), 3 (palette), 6 (RGBA), and all 5 scanline
 * filters. Returns null for anything it can't handle (interlaced, 16-bit, etc.)
 * so the caller can fall back to the OS viewer.
 */
export declare function decodePNG(buf: Buffer): DecodedImage | null;
/**
 * Render a decoded image as half-block ANSI lines scaled to fit `cols` columns
 * (each line is one terminal row = two image rows). Preserves aspect ratio;
 * terminal cells are ~2× tall as wide, which the half-block already accounts for
 * (2 pixels per cell vertically).
 */
export declare function renderHalfBlock(img: DecodedImage, cols: number, maxRows?: number): string[];
/**
 * Read an image file and render it inline as half-block ANSI lines, scaled to
 * `cols`. Returns null when the format isn't decodable here (JPEG/GIF/WEBP/…),
 * so the caller can fall back to the OS viewer. Never throws.
 */
export declare function imageToAnsi(absPath: string, cols: number, maxRows?: number): string[] | null;
/** Cheap dimensions probe for the metadata header (PNG only; null otherwise). */
export declare function imageDimensions(absPath: string): {
    width: number;
    height: number;
} | null;
