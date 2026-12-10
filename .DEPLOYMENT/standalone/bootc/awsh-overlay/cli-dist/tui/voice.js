/**
 * AitherVoice TTS — opt-in "speak Aither's answers aloud".
 *
 * Aither speaks in HER voice (AITHER_VOICE, `custom:aither`) unless the user names
 * another: Genesis says it for any signed-in caller (POST /voice-builds/platform-voice/
 * say), the door OS voice chat, AitherConnect and the Android app already use. Until
 * 2026-10-28 the shell defaulted to the stock "nova" -- the owner's rule is that Aither
 * never speaks in a stock voice, and a failure is reported, never re-voiced.
 *
 * A voice the user picks by name still works: `custom:<name>` (their workspace's voice,
 * through Genesis) or a stock name (the AitherVoice service, PerceptionMedia :8084,
 * compound prefix /voice, over HTTPS with the internal CA, falling back to HTTP).
 * Synthesises to a temp file and plays it via an OS player child-process — no audio npm
 * deps. Off by default; the REPL flips `enabled` via a /voice command and calls `say()`
 * with each finished answer, so playback is serialised (one utterance at a time) and
 * never blocks the UI.
 *
 * POST /voice/synthesize  { text, voice, speed, format, return_base64:true }
 *   → { success, audio_base64, format, duration_seconds, error }
 */
import { spawnSync, spawn } from 'node:child_process';
import { request as httpsRequest } from 'node:https';
import { request as httpRequest } from 'node:http';
import { writeFileSync, mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { amplitudeEnvelope, levelAt, parseWav } from './audio-envelope.js';
import { assertCredentialTarget } from '../credential-guard.js';
/** Workspace custom voices built through Genesis /voice-builds use the id `custom:<name>`. */
export const CUSTOM_VOICE_PREFIX = 'custom:';
export const isCustomVoice = (v) => typeof v === 'string' && v.startsWith(CUSTOM_VOICE_PREFIX) && v.length > CUSTOM_VOICE_PREFIX.length;
export const customVoiceName = (v) => v.slice(CUSTOM_VOICE_PREFIX.length);
/** The stock AitherVoice names: spoken only when the user picks one by name. */
export const STOCK_VOICES = ['nova', 'alloy', 'echo', 'fable', 'onyx', 'shimmer'];
/**
 * Aither's own voice -- the default. Genesis speaks it for ANY signed-in caller in any
 * workspace (the voice is family_tutor_voice.PLATFORM_VOICE from its home workspace).
 */
export const AITHER_VOICE = 'custom:aither';
export const PLATFORM_SAY_PATH = '/voice-builds/platform-voice/say';
/** Genesis caps one platform line (family_tutor_voice.MAX_CHARS); longer text goes in pieces. */
export const PLATFORM_SAY_MAX_CHARS = 240;
/** Pieces per utterance: 8 x 240 covers the 1600 chars the TUI sends, inside Genesis's
 *  40-a-minute per-caller cap. */
export const PLATFORM_SAY_MAX_PIECES = 8;
/** What `/voice on` asks Aither to say to prove her voice answers (cached by Genesis). */
export const AITHER_PROBE_LINE = 'Voice on.';
/** `/voice aither` and `/voice default` mean Aither's own voice (pure). */
export function resolveVoiceName(name) {
    const n = name.trim();
    return /^(aither|default)$/i.test(n) ? AITHER_VOICE : n;
}
/** The `/voice list` body (pure -- unit-tested): Aither first, the workspace's custom ids,
 *  then the stock names a user may pick. */
export function voiceListLines(custom) {
    const lines = [`  aither: ${AITHER_VOICE} (default: Aither's own voice)`];
    const own = custom.filter((v) => v !== AITHER_VOICE);
    if (own.length)
        lines.push(`  custom: ${own.join(', ')}`);
    else
        lines.push('  (no custom voices in this workspace)');
    lines.push(`  stock: ${STOCK_VOICES.join(', ')} (only when picked by name)`);
    return lines;
}
/**
 * The voice a saved ~/.aither/config.json `voice` block chose, or null for Aither's (pure).
 * Until 2026-10-28 every /voice speed change also wrote the then-default "nova", so a
 * bare "nova" without `picked` is that echo, not a choice -- it must not keep a stock
 * voice in place of Aither's.
 */
export function savedVoiceChoice(saved) {
    if (!saved || typeof saved.voice !== 'string' || !saved.voice.trim())
        return null;
    if (saved.picked === true)
        return saved.voice;
    return saved.voice === 'nova' ? null : saved.voice;
}
/** Split text into <= max-char pieces at sentence, then word, boundaries (pure). The same
 *  rule AitherConnect's chunkForSay uses for this door. */
export function chunkForSay(text, max = PLATFORM_SAY_MAX_CHARS) {
    const out = [];
    let rest = text.replace(/\s+/g, ' ').trim();
    while (rest.length > max) {
        const window = rest.slice(0, max);
        let cut = Math.max(window.lastIndexOf('. '), window.lastIndexOf('! '), window.lastIndexOf('? '));
        if (cut > 0)
            cut += 1;
        else
            cut = window.lastIndexOf(' ');
        if (cut <= 0)
            cut = max;
        out.push(rest.slice(0, cut).trim());
        rest = rest.slice(cut).trim();
    }
    if (rest)
        out.push(rest);
    return out;
}
/**
 * One WAV from several (pure): the pieces of one answer, played as one file so the
 * player, the lip-sync envelope and the reveal pacing see one utterance. Null when a
 * piece is not a WAV we can read or the pieces disagree on format.
 */
export function joinWav(parts) {
    const infos = parts.map((b) => parseWav(b));
    const first = infos[0];
    if (!first || infos.some((w) => !w || w.format !== first.format || w.channels !== first.channels
        || w.sampleRate !== first.sampleRate || w.bitsPerSample !== first.bitsPerSample))
        return null;
    const data = Buffer.concat(infos.map((w) => w.data));
    const blockAlign = first.channels * (first.bitsPerSample / 8);
    const head = Buffer.alloc(44);
    head.write('RIFF', 0, 'ascii');
    head.writeUInt32LE(36 + data.length, 4);
    head.write('WAVE', 8, 'ascii');
    head.write('fmt ', 12, 'ascii');
    head.writeUInt32LE(16, 16);
    head.writeUInt16LE(first.format, 20);
    head.writeUInt16LE(first.channels, 22);
    head.writeUInt32LE(first.sampleRate, 24);
    head.writeUInt32LE(first.sampleRate * blockAlign, 28);
    head.writeUInt16LE(blockAlign, 32);
    head.writeUInt16LE(first.bitsPerSample, 34);
    head.write('data', 36, 'ascii');
    head.writeUInt32LE(data.length, 40);
    return Buffer.concat([head, data]);
}
/** Seconds of audio in a WAV, or undefined when it is not one we can read (pure). */
export function wavSeconds(buf) {
    const w = parseWav(buf);
    if (!w)
        return undefined;
    const perSecond = w.sampleRate * w.channels * (w.bitsPerSample / 8);
    return perSecond > 0 ? w.data.length / perSecond : undefined;
}
/**
 * Genesis says a custom voice in up to 60 s (the first call uploads the model to the voice
 * plane), so the client waits a little longer than that.
 */
export const CUSTOM_SAY_TIMEOUT_MS = 65000;
/**
 * Genesis SayRequest bounds (routers/voice_builds.py): text 1..1000 chars, speed 0.5..2.0.
 * The TUI sends up to 1600 chars and speeds 0.25..4, which Genesis would reject with 422,
 * so the custom path fits the request to the contract (pure -- unit-tested).
 */
export const CUSTOM_SAY_MAX_CHARS = 1000;
export function customSayBody(text, speed) {
    let t = text.trim();
    if (t.length > CUSTOM_SAY_MAX_CHARS) {
        t = t.slice(0, CUSTOM_SAY_MAX_CHARS);
        const cut = t.lastIndexOf(' ');
        if (cut > CUSTOM_SAY_MAX_CHARS * 0.8)
            t = t.slice(0, cut);
    }
    const s = typeof speed === 'number' && Number.isFinite(speed) ? speed : 1.0;
    return { text: t, speed: Math.min(2.0, Math.max(0.5, s)) };
}
/** The Genesis path that speaks with a custom voice (pure -- unit-tested). */
export function customSayPath(voice) {
    return `/voice-builds/voices/${encodeURIComponent(customVoiceName(voice))}/say`;
}
/**
 * The caller's workspace custom voices as `custom:<name>` ids. An empty workspace, an
 * unreachable Genesis or an older Genesis without /voice-builds all give [] -- callers
 * render "no custom voices" rather than an error.
 */
export async function listCustomVoices(client) {
    if (!client)
        return [];
    try {
        const r = await client.getDetailed('/voice-builds/voices');
        if (!r || r.error || !Array.isArray(r.voices))
            return [];
        return r.voices
            .map((v) => (typeof v?.name === 'string' && v.name ? `${CUSTOM_VOICE_PREFIX}${v.name}` : ''))
            .filter(Boolean);
    }
    catch {
        return [];
    }
}
const DEFAULTS = { baseUrl: 'https://127.0.0.1:8084/voice', format: 'wav', speed: 1.0 };
// User-tunable playback rate (× normal). The service accepts 0.25–4.0; the
// controller default is brisker than 1.0 because the fleet voices read slow.
export const SPEED_MIN = 0.25;
export const SPEED_MAX = 4.0;
export const SPEED_DEFAULT = 1.25;
export const clampSpeed = (n) => Math.max(SPEED_MIN, Math.min(SPEED_MAX, n));
/**
 * How long an answer may be held back waiting for TTS before it is shown anyway (ms).
 *
 * Measured 2026-07-29: genesis returned a complete answer in 1.2s and the shell rendered it
 * at 33.7s, because speakSynced awaited synthesis before revealing a single character and a
 * cold edge-tts round-trip took 7.2s. The screen is simply BLANK for that whole window,
 * which is indistinguishable from a hung shell. Past this budget the text wins and the
 * audio catches up.
 */
export const REVEAL_BUDGET_MS = 900;
/** Build the STOCK service's /voice/synthesize body (pure — unit-tested). Only a stock voice
 *  the user picked reaches it: synthesize() sends Aither's and custom voices to Genesis. */
export function buildSynthesisBody(text, opts = {}) {
    return {
        text,
        voice: opts.voice ?? STOCK_VOICES[0],
        speed: opts.speed ?? DEFAULTS.speed,
        format: opts.format ?? DEFAULTS.format,
        return_base64: true,
    };
}
/** Parse a SynthesisResult into a decoded audio buffer (pure — unit-tested). */
export function parseSynthesisResult(json) {
    if (!json || json.success === false)
        return { ok: false, error: json?.error || 'synthesis failed' };
    if (typeof json.audio_base64 === 'string' && json.audio_base64.length) {
        return { ok: true, audio: Buffer.from(json.audio_base64, 'base64'), format: json.format || 'wav' };
    }
    return { ok: false, error: 'no audio_base64 in response' };
}
/**
 * Choose an OS audio-player command for `file` (pure — unit-tested).
 * Prefers ffplay (handles any format, silent) when present; else a
 * platform-native player. WAV is the safe default for the native players.
 */
export function pickPlayer(platform, hasFfplay, file) {
    if (hasFfplay)
        return { cmd: 'ffplay', args: ['-nodisp', '-autoexit', '-loglevel', 'quiet', file] };
    switch (platform) {
        case 'win32':
            // System.Media.SoundPlayer plays WAV synchronously without a UI window.
            return { cmd: 'powershell', args: ['-NoProfile', '-Command', `(New-Object Media.SoundPlayer '${file}').PlaySync()`] };
        case 'darwin':
            return { cmd: 'afplay', args: [file] };
        case 'linux':
            return { cmd: 'aplay', args: ['-q', file] };
        default:
            return null;
    }
}
function ffplayAvailable() {
    try {
        return spawnSync('ffplay', ['-version'], { stdio: 'ignore' }).status === 0;
    }
    catch {
        return false;
    }
}
async function httpJson(url, body, headers = {}, timeoutMs = 20000) {
    await assertCredentialTarget(url, headers);
    return new Promise((resolve, reject) => {
        const u = new URL(url);
        const payload = Buffer.from(JSON.stringify(body));
        const req = (u.protocol === 'https:' ? httpsRequest : httpRequest)(u, {
            method: 'POST',
            rejectUnauthorized: false, // internal CA
            headers: { 'Content-Type': 'application/json', 'Content-Length': payload.length, 'X-Caller-Type': 'PLATFORM', ...headers },
            timeout: timeoutMs,
        }, (res) => {
            const chunks = [];
            res.on('data', (c) => chunks.push(c));
            res.on('end', () => {
                try {
                    resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));
                }
                catch (e) {
                    reject(e);
                }
            });
        });
        req.on('error', reject);
        req.on('timeout', () => req.destroy(new Error('voice synth timeout')));
        req.write(payload);
        req.end();
    });
}
/** Synthesise `text` → a temp audio file path (try primary, fallback to secondary, HTTPS first, HTTP fallback). */
export async function synthesize(text, opts = {}) {
    const voice = opts.voice || AITHER_VOICE;
    if (voice === AITHER_VOICE)
        return synthesizeAither(text, opts);
    if (isCustomVoice(voice))
        return synthesizeCustom(text, voice, opts);
    const base = (opts.baseUrl ?? DEFAULTS.baseUrl).replace(/\/+$/, '');
    const fallback = opts.fallbackUrl?.replace(/\/+$/, '') || '';
    const headers = opts.headers ?? {};
    const body = buildSynthesisBody(text, { ...opts, voice });
    let json;
    try {
        json = await httpJson(`${base}/synthesize`, body, headers);
    }
    catch (e) {
        // HTTP fallback ONLY for a local https endpoint (dev). Remote/gateway stays HTTPS.
        if (/^https:\/\/(127\.0\.0\.1|localhost)/.test(base)) {
            try {
                json = await httpJson(`${base.replace('https://', 'http://')}/synthesize`, body, headers);
            }
            catch (e2) {
                // Try fallback endpoint if primary failed and fallback is configured.
                // Try it as-configured AND (for a local endpoint) the other scheme, so a
                // https-configured fallback still reaches the http-only adk bridge — this
                // is what keeps available() and synthesize() from disagreeing (the silent
                // "voice available but never speaks" no-op).
                if (fallback) {
                    const fbUrls = [`${fallback}/synthesize`];
                    if (/^https:\/\/(127\.0\.0\.1|localhost)/.test(fallback)) {
                        fbUrls.push(`${fallback.replace('https://', 'http://')}/synthesize`);
                    }
                    else if (/^http:\/\/(127\.0\.0\.1|localhost)/.test(fallback)) {
                        fbUrls.push(`${fallback.replace('http://', 'https://')}/synthesize`);
                    }
                    let got = false;
                    for (const fu of fbUrls) {
                        try {
                            json = await httpJson(fu, body, headers);
                            got = true;
                            break;
                        }
                        catch { /* try next */ }
                    }
                    if (!got)
                        return { ok: false, error: 'voice unreachable (primary + fallback)' };
                }
                else {
                    return { ok: false, error: `voice unreachable: ${e2?.message || e2}` };
                }
            }
        }
        else {
            return { ok: false, error: `voice unreachable: ${e?.message || e}` };
        }
    }
    return writeSynthesis(json);
}
/** Decode a synthesis reply and write it to a temp audio file. */
function writeSynthesis(json) {
    const parsed = parseSynthesisResult(json);
    if (!parsed.ok || !parsed.audio)
        return { ok: false, error: parsed.error };
    return writeAudio(parsed.audio, parsed.format || 'wav', Number(json.duration_seconds) || undefined);
}
/** Write audio bytes to a temp file the OS player can open. */
function writeAudio(audio, format, durationS) {
    const dir = join(tmpdir(), 'aither-voice');
    try {
        mkdirSync(dir, { recursive: true });
    }
    catch { /* */ }
    const file = join(dir, `speak_${process.pid}_${durationS || 0}.${format}`);
    writeFileSync(file, audio);
    return { ok: true, path: file, format, durationS };
}
/** One line (<= PLATFORM_SAY_MAX_CHARS) in Aither's voice, or why not. Never throws. */
async function sayAitherPiece(genesis, text) {
    let json;
    try {
        json = await genesis.requestDetailed('POST', PLATFORM_SAY_PATH, { text, format: 'wav' }, CUSTOM_SAY_TIMEOUT_MS);
    }
    catch (e) {
        return { ok: false, error: `Aither's voice: ${e?.message || e}` };
    }
    if (!json || json.error || typeof json.audio_base64 !== 'string' || !json.audio_base64) {
        return { ok: false, error: `Aither's voice: ${json?.error || 'no audio'}` };
    }
    return { ok: true, audio: Buffer.from(json.audio_base64, 'base64') };
}
/**
 * Speak with Aither's own voice through Genesis (POST /voice-builds/platform-voice/say
 * {text <= 240, format} -> {audio_base64, format, voice, cached}), a piece at a time,
 * joined into one WAV. Never falls back to another voice: a refusal is reported.
 */
async function synthesizeAither(text, opts) {
    if (!opts.genesis)
        return { ok: false, error: "Aither's voice needs a Genesis connection (sign in: awsh login)" };
    const pieces = chunkForSay(text).slice(0, PLATFORM_SAY_MAX_PIECES);
    if (!pieces.length)
        return { ok: false, error: 'nothing to say' };
    const wavs = [];
    for (const piece of pieces) {
        const got = await sayAitherPiece(opts.genesis, piece);
        if (!got.ok)
            return { ok: false, error: got.error };
        wavs.push(got.audio);
    }
    const audio = wavs.length === 1 ? wavs[0] : joinWav(wavs);
    if (!audio)
        return { ok: false, error: "Aither's voice: the pieces came back in different formats" };
    return writeAudio(audio, 'wav', wavSeconds(audio));
}
/**
 * Speak with a workspace custom voice through Genesis
 * (POST /voice-builds/voices/<name>/say {text, speed} -> {audio_base64, format, voice}).
 * Never falls back to a stock voice: a failure is reported, not silently re-voiced.
 */
async function synthesizeCustom(text, voice, opts) {
    if (!opts.genesis)
        return { ok: false, error: 'custom voices need a Genesis connection' };
    let json;
    try {
        json = await opts.genesis.requestDetailed('POST', customSayPath(voice), customSayBody(text, opts.speed), CUSTOM_SAY_TIMEOUT_MS);
    }
    catch (e) {
        return { ok: false, error: `custom voice: ${e?.message || e}` };
    }
    if (!json || json.error)
        return { ok: false, error: `custom voice: ${json?.error || 'no reply'}` };
    return writeSynthesis(json);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
/** Reveal `text` in ~N small steps spread across `durationMs`, appending deltas. */
async function revealOver(text, durationMs, append) {
    const steps = Math.max(1, Math.min(text.length, 140));
    const per = Math.ceil(text.length / steps);
    const interval = durationMs / Math.ceil(text.length / per);
    for (let i = 0; i < text.length; i += per) {
        append(text.slice(i, i + per));
        await sleep(interval);
    }
}
// ── Lip-sync: replay the real amplitude envelope alongside playback ───────────
//
// None of the OS players report loudness back, so the only way to drive a mouth from the
// ACTUAL speech is to decode the WAV ourselves (audio-envelope.ts) and walk the envelope on
// a timer while the player runs.
//
// The catch that made the first version look broken: the player does not start emitting
// audio the instant it is spawned. Measured on this box 2026-07-29 — 336 / 311 / 284 /
// 333 ms across 0.5 / 1 / 2 / 4 s files, i.e. a roughly CONSTANT ~316 ms of process +
// device startup, not a proportional one. Ignoring it makes the mouth lead the voice by a
// third of a second, which reads as "the lip-sync is wrong" rather than "it is early".
/** Startup overhead assumed before a self-calibrated sample exists (ms, measured). */
export const DEFAULT_PLAYER_STARTUP_MS = 316;
/** A sample outside this range is a stall or a clock artefact, not startup — discard it. */
const STARTUP_SAMPLE_MAX_MS = 2000;
let startupOffsetMs = DEFAULT_PLAYER_STARTUP_MS;
/**
 * Fold one measured sample into the running startup estimate (pure — unit-tested).
 *
 * An EWMA rather than a fresh reading: a single stalled spawn would otherwise pin the
 * mouth half a second late for the rest of the session. Out-of-range samples are refused
 * outright, which is why this returns `current` unchanged rather than clamping — a clamped
 * bogus sample still drags the estimate.
 */
export function nextStartupEstimate(current, sampleMs, weight = 0.3) {
    if (!Number.isFinite(sampleMs) || sampleMs < 0 || sampleMs > STARTUP_SAMPLE_MAX_MS)
        return current;
    return Math.round(current * (1 - weight) + sampleMs * weight);
}
/** The startup offset currently in use (ms). */
export function playerStartupOffsetMs() { return startupOffsetMs; }
/**
 * Level to emit at `elapsedMs` after SPAWN (pure — unit-tested).
 *
 * Shifting by the startup offset is the whole fix: during the first ~316 ms the player is
 * still opening the device, so the honest level is 0 (mouth shut), not `levels[0]`.
 */
export function levelTap(env, elapsedMs, offsetMs) {
    if (!env)
        return 0;
    return levelAt(env, elapsedMs - offsetMs);
}
let levelSink = null;
let currentLevel = 0;
/** Route every playback level to `fn` (the REPL wires this to Persona). null unhooks. */
export function setLevelSink(fn) { levelSink = fn; }
/** The level emitted most recently — the docked avatar reads this to pick a mouth frame. */
export function getLevel() { return currentLevel; }
function emitLevel(level, onLevel) {
    currentLevel = level;
    try {
        onLevel?.(level);
    }
    catch { /* a consumer must never break playback */ }
    try {
        levelSink?.(level);
    }
    catch { /* ditto */ }
}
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
export function transcodeToWav(file) {
    try {
        const r = spawnSync('ffmpeg', ['-v', 'quiet', '-i', file, '-ac', '1', '-ar', '16000', '-f', 'wav', 'pipe:1'], { maxBuffer: 64 * 1024 * 1024, timeout: 10_000 });
        if (r.status !== 0 || !r.stdout?.length)
            return null;
        return Buffer.from(r.stdout);
    }
    catch {
        return null;
    }
}
/** Decode `file` into an envelope, or null if we genuinely cannot read it. */
export function envelopeFor(file) {
    try {
        const direct = amplitudeEnvelope(readFileSync(file));
        if (direct)
            return direct;
        const wav = transcodeToWav(file);
        return wav ? amplitudeEnvelope(wav) : null;
    }
    catch {
        return null;
    }
}
/**
 * Play an audio file, resolving when playback ends (or immediately if no player).
 *
 * While it plays, the real amplitude envelope is walked on a timer and pushed to `onLevel`
 * and the module level sink. Undecodable audio yields NO levels at all rather than a
 * fabricated one — see the honest-failure note in audio-envelope.ts.
 */
export function play(file, onLevel) {
    return new Promise((resolve) => {
        const player = pickPlayer(process.platform, ffplayAvailable(), file);
        if (!player) {
            resolve();
            return;
        }
        const env = envelopeFor(file);
        let timer = null;
        const startedAt = Date.now();
        const stop = () => {
            if (timer) {
                clearInterval(timer);
                timer = null;
            }
            // Calibrate: wall-clock minus the audio's own duration IS the startup overhead.
            if (env && env.durationMs > 0) {
                startupOffsetMs = nextStartupEstimate(startupOffsetMs, Date.now() - startedAt - env.durationMs);
            }
            emitLevel(0, onLevel); // mouth shuts when the audio stops, always
            resolve();
        };
        try {
            const p = spawn(player.cmd, player.args, { stdio: 'ignore' });
            if (env) {
                timer = setInterval(() => {
                    emitLevel(levelTap(env, Date.now() - startedAt, startupOffsetMs), onLevel);
                }, env.windowMs);
                if (typeof timer.unref === 'function')
                    timer.unref();
            }
            p.on('exit', stop);
            p.on('error', stop);
        }
        catch {
            stop();
        }
    });
}
/**
 * Serialised voice controller for the REPL. `say()` queues utterances so answers
 * never overlap; enable/disable is a cheap toggle. All failures are swallowed so
 * voice never breaks the chat loop.
 */
export class VoiceController {
    enabled = false;
    opts;
    queue = Promise.resolve();
    speaking = false;
    /** The user's chosen rate — affect nudges AROUND this, never replaces it. */
    baseSpeed = SPEED_DEFAULT;
    lastArousal = 0;
    problem = '';
    constructor(opts = {}) {
        this.opts = opts;
        if (typeof opts.speed === 'number')
            this.baseSpeed = clampSpeed(opts.speed);
        this.opts.speed = this.baseSpeed;
    }
    /** Route live playback amplitude somewhere (the REPL sends it to Persona). null unhooks. */
    setLevelSink(fn) { setLevelSink(fn); }
    /** Amplitude of the audio playing right now, 0..1 (0 when silent or undecodable). */
    level() { return getLevel(); }
    isEnabled() { return this.enabled; }
    setVoice(voice) { this.opts.voice = resolveVoiceName(voice); }
    getVoice() { return this.opts.voice || AITHER_VOICE; }
    /** Why the last available() said no ('' when it said yes). */
    lastProblem() { return this.problem; }
    enable() { this.enabled = true; }
    disable() { this.enabled = false; }
    isSpeaking() { return this.speaking; }
    /** Set the user's base speaking rate (clamped to the service's 0.25–4.0). */
    setSpeed(speed) {
        this.baseSpeed = clampSpeed(speed);
        this.applySpeed();
        return this.baseSpeed;
    }
    getSpeed() { return this.baseSpeed; }
    /** The rate actually sent to the service (base × gentle affect nudge). */
    effectiveSpeed() { return this.opts.speed ?? this.baseSpeed; }
    applySpeed() {
        // Arousal adds up to +15% on top of the user's rate — excited talks a bit
        // faster, but the user's /voice speed choice always dominates.
        this.opts.speed = clampSpeed(this.baseSpeed * (1 + 0.15 * this.lastArousal));
    }
    /** Health probe against the configured base, fallback, and HTTP variants. */
    async available() {
        const voice = this.getVoice();
        this.problem = '';
        // Aither's voice: ask her to say one short line (Genesis caches it) -- the only proof
        // that the door answers for THIS caller.
        if (voice === AITHER_VOICE) {
            if (!this.opts.genesis) {
                this.problem = "Aither's voice needs a Genesis connection (sign in: awsh login)";
                return false;
            }
            const got = await sayAitherPiece(this.opts.genesis, AITHER_PROBE_LINE);
            if (!got.ok)
                this.problem = got.error;
            return got.ok;
        }
        // A custom voice is spoken by Genesis, not AitherVoice: it is available when the
        // caller's workspace lists it.
        if (isCustomVoice(voice)) {
            const ok = (await listCustomVoices(this.opts.genesis)).includes(voice);
            if (!ok)
                this.problem = `${voice} is not in this workspace`;
            return ok;
        }
        const base = (this.opts.baseUrl ?? DEFAULTS.baseUrl).replace(/\/+$/, '');
        const fallback = (this.opts.fallbackUrl ?? '').replace(/\/+$/, '') || '';
        const urls = [];
        // Add primary endpoint (HTTPS + HTTP for local)
        urls.push(`${base}/health`);
        if (/^https:\/\/(127\.0\.0\.1|localhost)/.test(base)) {
            urls.push(`${base.replace('https://', 'http://')}/health`);
        }
        // Add fallback endpoint if configured (HTTPS + HTTP for local)
        if (fallback) {
            urls.push(`${fallback}/health`);
            if (/^https:\/\/(127\.0\.0\.1|localhost)/.test(fallback)) {
                urls.push(`${fallback.replace('https://', 'http://')}/health`);
            }
        }
        for (const url of urls) {
            try {
                await assertCredentialTarget(url, this.opts.headers);
                const u = new URL(url);
                const ok = await new Promise((resolve) => {
                    const req = (u.protocol === 'https:' ? httpsRequest : httpRequest)(u, { method: 'GET', rejectUnauthorized: false, timeout: 3000, headers: this.opts.headers || {} }, (res) => { res.resume(); resolve((res.statusCode || 500) < 500); });
                    req.on('error', () => resolve(false));
                    req.on('timeout', () => { req.destroy(); resolve(false); });
                    req.end();
                });
                if (ok)
                    return true;
            }
            catch { /* try next url */ }
        }
        this.problem = `AitherVoice not reachable at ${base}`;
        return false;
    }
    /**
     * Modulate prosody from AitherSense affect. AitherVoice ALSO reads affect
     * server-side (its backends shape prosody from mood/valence/arousal), so this
     * is a reinforcing client-side nudge, not the sole source: arousal adds a
     * small speed-up on top of the user's base rate (see applySpeed) — it must
     * never override a /voice speed choice.
     */
    setAffect(affect) {
        if (!affect)
            return;
        const ar = typeof affect.arousal === 'number' ? affect.arousal : 0.4;
        this.lastArousal = Math.max(0, Math.min(1, ar));
        this.applySpeed();
    }
    /**
     * Speak `text` AND drive a text reveal paced to the audio, so the printed
     * words appear as Aither says them (fixes the "instant text, slow late voice"
     * desync). `reveal(delta)` receives incremental chunks; call it to append to
     * the output pane. Falls back to revealing everything at once if voice is
     * disabled or synthesis fails. Awaits until playback + reveal both finish.
     */
    async speakSynced(text, reveal) {
        const full = text ?? '';
        if (!this.enabled || !full.trim()) {
            reveal(full);
            return { ok: true };
        }
        try {
            const clean = full.replace(/```[\s\S]*?```/g, ' code block ').replace(/[*_`#>]/g, '');
            const synth = synthesize(clean.slice(0, 1600), this.opts);
            // Attach a catch NOW: if the budget wins the race nobody awaits `synth` on this
            // tick, and an unattached rejection takes the process down.
            synth.catch(() => { });
            // Race synthesis against the budget. Awaiting synthesis before revealing ANYTHING is
            // what blanked the screen for 33.7s against a 1.2s answer: cold edge-tts is a cloud
            // round-trip, and the user is left staring at nothing with no way to tell that the
            // answer already arrived.
            let budgetTimer;
            const budget = new Promise((res) => {
                budgetTimer = setTimeout(() => res('budget'), REVEAL_BUDGET_MS);
            });
            const winner = await Promise.race([synth.then(() => 'synth').catch(() => 'synth'), budget]);
            if (budgetTimer)
                clearTimeout(budgetTimer);
            if (winner === 'budget') {
                // Text NOW, audio when it lands. No paced reveal — pacing to a duration we do not
                // yet know would desync worse than not pacing at all.
                reveal(full);
                this.queue = this.queue.then(async () => {
                    if (!this.enabled)
                        return;
                    try {
                        const r = await synth;
                        if (r.ok && r.path) {
                            this.speaking = true;
                            await play(r.path);
                        }
                    }
                    catch { /* swallow — voice must never break the loop */ }
                    finally {
                        this.speaking = false;
                    }
                });
                return { ok: true, deferred: true };
            }
            const r = await synth;
            if (!r.ok || !r.path) {
                // Synthesis failed — reveal the text at once (NOT the paced/talking loop) so
                // we never fake a speaking mouth when there's no audio. Report why.
                reveal(full);
                return { ok: false, error: r.error };
            }
            this.speaking = true; // she is ACTUALLY speaking now → mouth animates
            // Estimate duration: prefer the service value; else ~15 chars/sec of speech.
            const durationMs = Math.max(600, Math.round((r.durationS || full.length / 15) * 1000));
            const playing = play(r.path); // audio starts now
            await revealOver(full, durationMs, reveal); // text types out over the same window
            await playing;
            return { ok: true };
        }
        catch (e) {
            reveal(full);
            return { ok: false, error: e?.message || 'voice error' };
        }
        finally {
            this.speaking = false;
        }
    }
    /** Queue `text` to be spoken (no-op when disabled). Never throws. */
    say(text) {
        if (!this.enabled || !text.trim())
            return;
        const clean = text.replace(/```[\s\S]*?```/g, ' code block ').replace(/[*_`#>]/g, '').slice(0, 1200);
        this.queue = this.queue.then(async () => {
            if (!this.enabled)
                return;
            this.speaking = true;
            try {
                const r = await synthesize(clean, this.opts);
                if (r.ok && r.path)
                    await play(r.path);
            }
            catch { /* swallow — voice must never break the loop */ }
            finally {
                this.speaking = false;
            }
        });
    }
}
