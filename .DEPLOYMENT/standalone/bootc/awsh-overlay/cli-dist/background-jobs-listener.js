/**
 * Persistent background job listener via /chat/session-events SSE.
 *
 * Connects once at startup and keeps the connection open for the TUI lifetime,
 * auto-reconnecting on drop. Emits typed events (job_started, job_update, job_gate,
 * job_done, heartbeat) as they stream from the server.
 *
 * IMPORTANT: This is background-safe. All listeners are called within try/catch
 * so a rendering fault never crashes the TUI. Listeners can queue work until
 * turn boundaries (check queuedInputs length).
 */
/** Manage a persistent SSE connection to /chat/session-events. */
export class BackgroundJobsListener {
    client;
    sessionId;
    abortController;
    parentAbort;
    listeners = [];
    reconnectTimer = null;
    reconnectDelay = 1000;
    maxReconnectDelay = 30000;
    closed = false;
    constructor(opts) {
        this.client = opts.client;
        this.sessionId = opts.sessionId;
        this.parentAbort = opts.abortSignal;
        this.abortController = new AbortController();
    }
    /** Register a callback that fires on each job event. */
    onEvent(listener) {
        this.listeners.push(listener);
    }
    /** Start the background connection. */
    start() {
        if (this.closed)
            return;
        this.connect();
    }
    /** Close the listener and clean up timers. */
    close() {
        this.closed = true;
        this.abortController.abort();
        if (this.reconnectTimer)
            clearTimeout(this.reconnectTimer);
    }
    async connect() {
        if (this.closed || this.abortController.signal.aborted)
            return;
        try {
            await this.streamEvents();
        }
        catch (err) {
            // Stream ended or connection failed — schedule reconnect
            if (!this.closed && !this.abortController.signal.aborted && err?.name !== 'AbortError') {
                this.scheduleReconnect();
            }
        }
    }
    async streamEvents() {
        const url = `${this.client.baseUrl}/chat/session-events?session_id=${encodeURIComponent(this.sessionId)}`;
        try {
            const r = await fetch(url, {
                headers: { 'X-Caller-Type': 'PLATFORM', ...this.client.getAuthHeaders() },
                // Parent abort (shell exit) + our own abort controller
                signal: AbortSignal.any([this.parentAbort || { aborted: false }, this.abortController.signal]),
            });
            if (r.status === 404 || r.status === 501) {
                // Standalone adk.server backends do not serve /chat/session-events; stop cleanly without reconnect spam.
                this.close();
                return;
            }
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            const body = r.body;
            if (!body)
                throw new Error('No response body');
            const reader = body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            this.reconnectDelay = 1000; // reset backoff on successful connect
            try {
                while (true) {
                    const { done, value } = await reader.read();
                    if (done)
                        break;
                    buffer += decoder.decode(value, { stream: true });
                    buffer = buffer.replace(/\r\n/g, '\n');
                    const parts = buffer.split('\n\n');
                    buffer = parts.pop() || '';
                    for (const part of parts) {
                        if (!part.trim())
                            continue;
                        const event = this.parseBlock(part);
                        if (event)
                            this.emitEvent(event);
                    }
                }
            }
            finally {
                reader.releaseLock();
            }
        }
        catch (err) {
            if (err?.name === 'AbortError')
                throw err; // parent or local abort — propagate
            throw err; // transient error — will reconnect
        }
    }
    parseBlock(block) {
        let eventType;
        let eventData = null;
        for (const line of block.split('\n')) {
            if (line.startsWith('event: ')) {
                eventType = line.slice(7).trim();
            }
            else if (line.startsWith('data: ')) {
                try {
                    eventData = JSON.parse(line.slice(6));
                }
                catch {
                    return null;
                }
            }
        }
        if (!eventData)
            return null;
        if (eventType && !eventData.type)
            eventData.type = eventType;
        return eventData;
    }
    emitEvent(event) {
        for (const listener of this.listeners) {
            try {
                listener(event);
            }
            catch (err) {
                // Listener faults are silent — never crash the TUI. Log to stderr so the
                // user can diagnose if they enable debug logging, but the shell keeps running.
                process.stderr.write(`[background-jobs-listener] event handler error: ${err?.message || err}\n`);
            }
        }
    }
    scheduleReconnect() {
        if (this.closed || this.reconnectTimer)
            return;
        const delay = Math.min(this.reconnectDelay, this.maxReconnectDelay);
        this.reconnectTimer = setTimeout(() => {
            this.reconnectTimer = null;
            if (!this.closed) {
                this.reconnectDelay = Math.min(this.reconnectDelay * 2, this.maxReconnectDelay);
                this.connect();
            }
        }, delay);
    }
}
