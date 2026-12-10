/**
 * Zero-dependency WAV → amplitude envelope, for driving a mouth from real audio.
 *
 * AitherVoice synthesises to a temp file which we hand to an OS player (ffplay /
 * SoundPlayer / afplay / aplay). None of those report loudness back, so the only way
 * to lip-sync to the ACTUAL speech is to read the samples ourselves and replay the
 * envelope on a timer alongside playback. Same spirit as portrait.ts: parse the
 * container by hand rather than take an audio dependency.
 *
 * Pure functions — no I/O, no timers — so the envelope maths is unit-testable and the
 * scheduling lives in voice.ts.
 *
 * HONEST FAILURE: anything we cannot decode returns `null`, and the caller then leaves
 * the consumer on its coarse speaking/idle state. We never synthesise a fake envelope —
 * a plausible-looking mouth that does not match the audio is worse than no mouth,
 * because it looks like the feature works.
 */
export interface WavInfo {
    format: number;
    channels: number;
    sampleRate: number;
    bitsPerSample: number;
    data: Buffer;
}
/**
 * Parse a RIFF/WAVE buffer into its format + PCM payload.
 *
 * Walks the chunk list rather than assuming the canonical 44-byte header — TTS
 * backends routinely emit `LIST`/`fact`/`cue ` chunks before `data`, and a fixed
 * offset silently reads metadata as audio (which decodes to noise, i.e. a mouth that
 * flaps at random). Returns null on anything malformed or unsupported.
 */
export declare function parseWav(buf: Buffer): WavInfo | null;
export interface Envelope {
    /** Duration of each level bucket, ms. */
    windowMs: number;
    /** Per-window loudness, 0..1, normalised so the loudest window is 1. */
    levels: number[];
    /** Total audio duration in ms (from the sample count, not the file size). */
    durationMs: number;
}
/**
 * Default window: ~18 buckets/sec. Chosen deliberately — fast enough to read as
 * speech, slow enough that pushing each level over a loopback socket stays cheap
 * (Persona ignores levels ≤ 0.025, so finer granularity buys nothing visible).
 */
export declare const DEFAULT_WINDOW_MS = 55;
/**
 * RMS loudness per window, normalised to the loudest window.
 *
 * Normalising to the PEAK (not to full scale) is what makes this work across
 * backends: a quiet TTS voice would otherwise never open the mouth, since a -20dBFS
 * render peaks around 0.1 in absolute terms. RMS rather than peak amplitude because
 * peak tracks transients (plosives, clicks) while RMS tracks perceived loudness,
 * which is what a mouth should follow.
 */
export declare function amplitudeEnvelope(buf: Buffer, windowMs?: number): Envelope | null;
/**
 * Level at `elapsedMs` into playback, or 0 past the end.
 * Separate from the envelope so the playback timer stays trivial and testable.
 */
export declare function levelAt(env: Envelope, elapsedMs: number): number;
