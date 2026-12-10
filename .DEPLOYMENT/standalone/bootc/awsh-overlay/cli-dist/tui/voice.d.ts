import { type Envelope } from './audio-envelope.js';
export interface VoiceOptions {
    baseUrl?: string;
    fallbackUrl?: string;
    headers?: Record<string, string>;
    voice?: string;
    format?: string;
    speed?: number;
    /** Genesis client for workspace custom voices (`custom:<name>`). Unset = stock voices only. */
    genesis?: GenesisVoiceClient;
}
/**
 * The slice of GenesisClient the custom-voice path needs (structural, so this module does
 * not import client.ts and tests can pass a plain mock). Both methods resolve to the parsed
 * JSON on success or `{ error, status }` on failure -- they never throw.
 */
export interface GenesisVoiceClient {
    requestDetailed(method: 'GET' | 'POST', path: string, body?: Record<string, any>, timeoutMs?: number): Promise<any>;
    getDetailed(path: string): Promise<any>;
}
/** Workspace custom voices built through Genesis /voice-builds use the id `custom:<name>`. */
export declare const CUSTOM_VOICE_PREFIX = "custom:";
export declare const isCustomVoice: (v: string | undefined | null) => boolean;
export declare const customVoiceName: (v: string) => string;
/** The stock AitherVoice names: spoken only when the user picks one by name. */
export declare const STOCK_VOICES: readonly ["nova", "alloy", "echo", "fable", "onyx", "shimmer"];
/**
 * Aither's own voice -- the default. Genesis speaks it for ANY signed-in caller in any
 * workspace (the voice is family_tutor_voice.PLATFORM_VOICE from its home workspace).
 */
export declare const AITHER_VOICE = "custom:aither";
export declare const PLATFORM_SAY_PATH = "/voice-builds/platform-voice/say";
/** Genesis caps one platform line (family_tutor_voice.MAX_CHARS); longer text goes in pieces. */
export declare const PLATFORM_SAY_MAX_CHARS = 240;
/** Pieces per utterance: 8 x 240 covers the 1600 chars the TUI sends, inside Genesis's
 *  40-a-minute per-caller cap. */
export declare const PLATFORM_SAY_MAX_PIECES = 8;
/** What `/voice on` asks Aither to say to prove her voice answers (cached by Genesis). */
export declare const AITHER_PROBE_LINE = "Voice on.";
/** `/voice aither` and `/voice default` mean Aither's own voice (pure). */
export declare function resolveVoiceName(name: string): string;
/** The `/voice list` body (pure -- unit-tested): Aither first, the workspace's custom ids,
 *  then the stock names a user may pick. */
export declare function voiceListLines(custom: string[]): string[];
/**
 * The voice a saved ~/.aither/config.json `voice` block chose, or null for Aither's (pure).
 * Until 2026-10-28 every /voice speed change also wrote the then-default "nova", so a
 * bare "nova" without `picked` is that echo, not a choice -- it must not keep a stock
 * voice in place of Aither's.
 */
export declare function savedVoiceChoice(saved: any): string | null;
/** Split text into <= max-char pieces at sentence, then word, boundaries (pure). The same
 *  rule AitherConnect's chunkForSay uses for this door. */
export declare function chunkForSay(text: string, max?: number): string[];
/**
 * One WAV from several (pure): the pieces of one answer, played as one file so the
 * player, the lip-sync envelope and the reveal pacing see one utterance. Null when a
 * piece is not a WAV we can read or the pieces disagree on format.
 */
export declare function joinWav(parts: Buffer[]): Buffer | null;
/** Seconds of audio in a WAV, or undefined when it is not one we can read (pure). */
export declare function wavSeconds(buf: Buffer): number | undefined;
/**
 * Genesis says a custom voice in up to 60 s (the first call uploads the model to the voice
 * plane), so the client waits a little longer than that.
 */
export declare const CUSTOM_SAY_TIMEOUT_MS = 65000;
/**
 * Genesis SayRequest bounds (routers/voice_builds.py): text 1..1000 chars, speed 0.5..2.0.
 * The TUI sends up to 1600 chars and speeds 0.25..4, which Genesis would reject with 422,
 * so the custom path fits the request to the contract (pure -- unit-tested).
 */
export declare const CUSTOM_SAY_MAX_CHARS = 1000;
export declare function customSayBody(text: string, speed: number | undefined): {
    text: string;
    speed: number;
};
/** The Genesis path that speaks with a custom voice (pure -- unit-tested). */
export declare function customSayPath(voice: string): string;
/**
 * The caller's workspace custom voices as `custom:<name>` ids. An empty workspace, an
 * unreachable Genesis or an older Genesis without /voice-builds all give [] -- callers
 * render "no custom voices" rather than an error.
 */
export declare function listCustomVoices(client: GenesisVoiceClient | undefined): Promise<string[]>;
export declare const SPEED_MIN = 0.25;
export declare const SPEED_MAX = 4;
export declare const SPEED_DEFAULT = 1.25;
export declare const clampSpeed: (n: number) => number;
/**
 * How long an answer may be held back waiting for TTS before it is shown anyway (ms).
 *
 * Measured 2026-07-29: genesis returned a complete answer in 1.2s and the shell rendered it
 * at 33.7s, because speakSynced awaited synthesis before revealing a single character and a
 * cold edge-tts round-trip took 7.2s. The screen is simply BLANK for that whole window,
 * which is indistinguishable from a hung shell. Past this budget the text wins and the
 * audio catches up.
 */
export declare const REVEAL_BUDGET_MS = 900;
/** Build the STOCK service's /voice/synthesize body (pure — unit-tested). Only a stock voice
 *  the user picked reaches it: synthesize() sends Aither's and custom voices to Genesis. */
export declare function buildSynthesisBody(text: string, opts?: VoiceOptions): Record<string, unknown>;
/** Parse a SynthesisResult into a decoded audio buffer (pure — unit-tested). */
export declare function parseSynthesisResult(json: any): {
    ok: boolean;
    audio?: Buffer;
    format?: string;
    error?: string;
};
/**
 * Choose an OS audio-player command for `file` (pure — unit-tested).
 * Prefers ffplay (handles any format, silent) when present; else a
 * platform-native player. WAV is the safe default for the native players.
 */
export declare function pickPlayer(platform: NodeJS.Platform, hasFfplay: boolean, file: string): {
    cmd: string;
    args: string[];
} | null;
/** Synthesise `text` → a temp audio file path (try primary, fallback to secondary, HTTPS first, HTTP fallback). */
export declare function synthesize(text: string, opts?: VoiceOptions): Promise<{
    ok: boolean;
    path?: string;
    format?: string;
    durationS?: number;
    error?: string;
}>;
/** Startup overhead assumed before a self-calibrated sample exists (ms, measured). */
export declare const DEFAULT_PLAYER_STARTUP_MS = 316;
/**
 * Fold one measured sample into the running startup estimate (pure — unit-tested).
 *
 * An EWMA rather than a fresh reading: a single stalled spawn would otherwise pin the
 * mouth half a second late for the rest of the session. Out-of-range samples are refused
 * outright, which is why this returns `current` unchanged rather than clamping — a clamped
 * bogus sample still drags the estimate.
 */
export declare function nextStartupEstimate(current: number, sampleMs: number, weight?: number): number;
/** The startup offset currently in use (ms). */
export declare function playerStartupOffsetMs(): number;
/**
 * Level to emit at `elapsedMs` after SPAWN (pure — unit-tested).
 *
 * Shifting by the startup offset is the whole fix: during the first ~316 ms the player is
 * still opening the device, so the honest level is 0 (mouth shut), not `levels[0]`.
 */
export declare function levelTap(env: Envelope | null, elapsedMs: number, offsetMs: number): number;
/** Route every playback level to `fn` (the REPL wires this to Persona). null unhooks. */
export declare function setLevelSink(fn: ((level: number) => void) | null): void;
/** The level emitted most recently — the docked avatar reads this to pick a mouth frame. */
export declare function getLevel(): number;
/**
 * PCM for `file` when it is not already a WAV we can read, via ffmpeg.
 *
 * AitherVoice IGNORES the requested format: `buildSynthesisBody` asks for wav and the
 * service answers mp3 every time (verified 2026-07-30 — `format:"mp3"` in the JSON and an
 * `ff f3` MPEG frame sync in the bytes, for BOTH `format:"wav"` and `format:"mp3"`
 * requests). audio-envelope.ts honestly returns null for that, which is correct and also
 * means the whole lip-sync path was INERT in production: no levels, no error, a mouth that
 * simply never moved from real amplitude. Nothing looked broken.
 *
 * No npm dependency is added — ffmpeg ships with the ffplay this module already prefers as
 * its player, so on any box that can play the audio well we can also measure it. If ffmpeg
 * is absent we still return null rather than inventing an envelope.
 */
export declare function transcodeToWav(file: string): Buffer | null;
/** Decode `file` into an envelope, or null if we genuinely cannot read it. */
export declare function envelopeFor(file: string): Envelope | null;
/**
 * Play an audio file, resolving when playback ends (or immediately if no player).
 *
 * While it plays, the real amplitude envelope is walked on a timer and pushed to `onLevel`
 * and the module level sink. Undecodable audio yields NO levels at all rather than a
 * fabricated one — see the honest-failure note in audio-envelope.ts.
 */
export declare function play(file: string, onLevel?: (level: number) => void): Promise<void>;
/**
 * Serialised voice controller for the REPL. `say()` queues utterances so answers
 * never overlap; enable/disable is a cheap toggle. All failures are swallowed so
 * voice never breaks the chat loop.
 */
export declare class VoiceController {
    private enabled;
    private opts;
    private queue;
    private speaking;
    /** The user's chosen rate — affect nudges AROUND this, never replaces it. */
    private baseSpeed;
    private lastArousal;
    private problem;
    constructor(opts?: VoiceOptions);
    /** Route live playback amplitude somewhere (the REPL sends it to Persona). null unhooks. */
    setLevelSink(fn: ((level: number) => void) | null): void;
    /** Amplitude of the audio playing right now, 0..1 (0 when silent or undecodable). */
    level(): number;
    isEnabled(): boolean;
    setVoice(voice: string): void;
    getVoice(): string;
    /** Why the last available() said no ('' when it said yes). */
    lastProblem(): string;
    enable(): void;
    disable(): void;
    isSpeaking(): boolean;
    /** Set the user's base speaking rate (clamped to the service's 0.25–4.0). */
    setSpeed(speed: number): number;
    getSpeed(): number;
    /** The rate actually sent to the service (base × gentle affect nudge). */
    effectiveSpeed(): number;
    private applySpeed;
    /** Health probe against the configured base, fallback, and HTTP variants. */
    available(): Promise<boolean>;
    /**
     * Modulate prosody from AitherSense affect. AitherVoice ALSO reads affect
     * server-side (its backends shape prosody from mood/valence/arousal), so this
     * is a reinforcing client-side nudge, not the sole source: arousal adds a
     * small speed-up on top of the user's base rate (see applySpeed) — it must
     * never override a /voice speed choice.
     */
    setAffect(affect: {
        arousal?: number;
        valence?: number;
    } | null): void;
    /**
     * Speak `text` AND drive a text reveal paced to the audio, so the printed
     * words appear as Aither says them (fixes the "instant text, slow late voice"
     * desync). `reveal(delta)` receives incremental chunks; call it to append to
     * the output pane. Falls back to revealing everything at once if voice is
     * disabled or synthesis fails. Awaits until playback + reveal both finish.
     */
    speakSynced(text: string, reveal: (delta: string) => void): Promise<{
        ok: boolean;
        error?: string;
        deferred?: boolean;
    }>;
    /** Queue `text` to be spoken (no-op when disabled). Never throws. */
    say(text: string): void;
}
