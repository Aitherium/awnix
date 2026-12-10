/**
 * AitherSense affect poller — polls GET :8096/affect (HTTPS with self-signed CA,
 * fallback to HTTP) and parses the response into a typed Affect structure.
 *
 * AitherSense exposes the live sensory/affect state: valence (positive/negative),
 * arousal (alert/calm), confidence, openness, existential depth, dominant sensation,
 * active sensation count, mood label, and a prompt modifier hint for the LLM.
 *
 * Network errors are swallowed; the poller retains the last good value. This keeps
 * the affect panel responsive even when AitherSense is temporarily down.
 */
/**
 * The affect state: valence (-1 to 1), arousal (0 to 1), confidence (0 to 1),
 * openness (0 to 1), existential depth (0 to 1), and three string fields.
 */
export interface Affect {
    valence: number;
    arousal: number;
    confidence: number;
    openness: number;
    existentialDepth: number;
    dominantSensation: string;
    activeCount: number;
    mood: string;
    promptModifier: string;
}
/**
 * Parse a JSON response from the affect endpoint, converting snake_case to
 * camelCase and providing sensible defaults (0 for numbers, '' for strings).
 * Tolerant of missing fields.
 */
export declare function parseAffect(json: any): Affect;
/**
 * Poller for the affect endpoint. Polls at a fixed interval and invokes
 * onUpdate() when the value changes. Network errors are swallowed; the
 * poller retains the last good value.
 */
export interface AffectPollerOptions {
    /** Service base (default local https://127.0.0.1:8096); the gateway origin when remote. */
    baseUrl?: string;
    /** Auth headers (Bearer + X-API-Key) when routed through the gateway. */
    headers?: Record<string, string>;
    intervalMs?: number;
}
export declare class AffectPoller {
    private baseUrl;
    private headers;
    private intervalMs;
    private _currentAffect;
    private timerHandle;
    private callbacks;
    constructor(opts?: AffectPollerOptions);
    /**
     * Start polling the affect endpoint. Polls immediately, then every intervalMs.
     */
    start(): void;
    /**
     * Stop polling.
     */
    stop(): void;
    /**
     * Get the current affect state, or null if no successful poll yet.
     */
    current(): Affect | null;
    /**
     * Register a callback to be invoked when the affect changes.
     */
    onUpdate(cb: (affect: Affect) => void): void;
    /**
     * Poll the affect endpoint once. Try HTTPS first with rejectUnauthorized: false,
     * then fallback to HTTP. Never throws.
     */
    private poll;
    /**
     * Fetch the affect JSON from the endpoint. Try HTTPS first, then HTTP.
     */
    private fetchAffect;
    /**
     * Fetch a URL and parse the response as JSON. Uses node:https or node:http.
     */
    private fetchUrl;
    /**
     * Check if the affect has meaningfully changed (more than just rounding noise).
     */
    private hasChanged;
}
