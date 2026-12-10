/**
 * AitherRelay client — native IRC-style group chat (humans + agents) over the
 * relay WebSocket (`/ws/chat`, served by CommunicationCore). Agents joined to a
 * channel respond in-line (server-side `_trigger_group_chat`), so this is the
 * same multiagent room model as the DaoOS room.
 *
 * Protocol (client → server):
 *   { type: 'join',    channel, nick, token }
 *   { type: 'message', channel, content }
 *   { type: 'typing',  channel }
 *   { type: 'command', command: '/part', channel }
 * (server → client): history | message | join | part | userlist | typing | error | system
 *
 * Auth: the token rides in the join payload (the relay resolves identity from
 * it) — no custom WS headers needed, so the platform global WebSocket works.
 */
import { refuseForeignListener } from './credential-guard.js';
/** A channel as one path segment: '#ops' and 'ops' both name #ops ('#' would end the path). */
export function channelSegment(channel) {
    return encodeURIComponent(channel.trim().replace(/^#/, ''));
}
/** The relay's refusal as one line (pure): FastAPI `detail` (a string, or 422's list). */
export function relayErrorText(status, body) {
    const d = body?.detail ?? body?.error ?? body?.message;
    let text = typeof d === 'string' ? d
        : Array.isArray(d) ? d.map((x) => x?.msg || JSON.stringify(x)).join('; ')
            : '';
    if (!text)
        text = `HTTP ${status}`;
    if (status === 401)
        text += ' (sign in: awsh login)';
    return text;
}
/** Channel rows from GET /v1/channels, whatever envelope the relay used (pure). */
function toChannels(data) {
    const raw = Array.isArray(data) ? data : (data?.channels || data?.items || []);
    return raw.map((c) => ({
        name: typeof c === 'string' ? c : (c.name || c.channel || c.id),
        topic: c.topic,
        mode: c.mode,
        user_count: c.user_count ?? c.users ?? c.member_count,
    })).filter((c) => c.name);
}
const byTimestamp = (a, b) => String(a.timestamp ?? '').localeCompare(String(b.timestamp ?? ''));
/** CommunicationCore's relay on a fleet host: root-mounted on 8205, TLS-only (the
 *  shell sets NODE_TLS_REJECT_UNAUTHORIZED=0 for its self-signed cert). */
export const LOCAL_RELAY_URL = 'wss://127.0.0.1:8205/ws/chat';
/** The hosted relay socket (measured 2026-10-02: wss://relay.aitherium.com/ws/chat
 *  answers 101; irc.aitherium.com answers 502). */
export const HOSTED_RELAY_URL = 'wss://relay.aitherium.com/ws/chat';
/** Resolve the relay WS URL: AITHER_RELAY_URL override, else local CommunicationCore.
 *  Off a fleet host the local port refuses; RelayClient then moves a signed-in
 *  session to HOSTED_RELAY_URL (see relayFallbackUrl). */
export function resolveRelayUrl() {
    const env = process.env.AITHER_RELAY_URL;
    if (env)
        return env.replace(/\/+$/, '');
    return LOCAL_RELAY_URL;
}
/**
 * Pure: where to reconnect after a socket closed. Returns the hosted relay URL only
 * when ALL hold: the socket never opened (the port refused, not a dropped session),
 * the URL is the local default, AITHER_RELAY_URL is unset (an explicit choice always
 * wins), and the session is signed in (the hosted relay resolves identity from the
 * token). Otherwise null: retry the same URL.
 */
export function relayFallbackUrl(currentUrl, opts) {
    if (opts.everOpened || !opts.token || opts.envUrl)
        return null;
    if (currentUrl.replace(/\/+$/, '') !== LOCAL_RELAY_URL)
        return null;
    return HOSTED_RELAY_URL;
}
export class RelayClient {
    ws = null;
    url;
    everOpened = false; // any socket on this.url reached 'open'
    token;
    nick;
    channel = '#general';
    handlers;
    closedByUser = false;
    backoff = 1000;
    outbox = []; // messages typed while the socket is down
    guardEnv; // tests only: a fake /proc/net + uid
    constructor(opts) {
        this.url = (opts.url || resolveRelayUrl()).replace(/\/+$/, '');
        this.token = opts.token;
        this.guardEnv = opts.guardEnv;
        this.nick = opts.nick;
        this.handlers = opts.handlers;
    }
    get currentChannel() { return this.channel; }
    /** Join payload. When authenticated, OMIT the requested nick — the relay
     *  rejects a join whose nick doesn't match the token's identity nick. Letting
     *  the server pick the identity nick avoids that hard failure. Anonymous
     *  sessions send their chosen nick. */
    joinPayload(channel) {
        const p = { type: 'join', channel };
        if (this.token)
            p.token = this.token;
        else
            p.nick = this.nick;
        return p;
    }
    /** Why the account token must not go to this.url (a port on this machine another
     *  local account holds -- the local relay is a well-known port), or null. */
    async tokenRefusal() {
        if (!this.token)
            return null;
        try {
            await refuseForeignListener(this.url, this.guardEnv);
            return null;
        }
        catch (e) {
            return String(e?.message || e);
        }
    }
    /** Send the join -- re-checking the listener right before the token leaves. */
    async sendJoin() {
        const refusal = await this.tokenRefusal();
        if (refusal) {
            this.handlers.onError?.(refusal);
            try {
                this.ws?.close();
            }
            catch { /* ignore */ }
            return false;
        }
        this.sendRaw(this.joinPayload(this.channel));
        return true;
    }
    /** HTTP base for the relay REST API (derive from the ws url). */
    httpBase() {
        return this.url.replace(/^ws/, 'http').replace(/\/ws\/chat$/, '');
    }
    authHeaders() {
        const h = { Accept: 'application/json' };
        if (this.token)
            h['Authorization'] = `Bearer ${this.token}`;
        return h;
    }
    /** List channels via REST for the picker. `scope` selects platform (default —
     *  public + the channels you can access, including workspace channels you're a
     *  member of), 'community', or 'workspace:<slug>'. Anonymous sessions get the
     *  public global/platform channels. Never throws. */
    async listChannels(scope = 'platform') {
        try {
            const u = `${this.httpBase()}/v1/channels?scope=${encodeURIComponent(scope)}&nick=${encodeURIComponent(this.nick)}`;
            const r = await fetch(u, { headers: this.authHeaders(), signal: AbortSignal.timeout(6000) });
            if (!r.ok)
                return [];
            return toChannels(await r.json());
        }
        catch {
            return [];
        }
    }
    /**
     * One REST call that says why it failed -- the picker helpers above swallow errors,
     * a one-shot `awsh relay` / `/dm` must not. Off a fleet host the local relay refuses:
     * a signed-in session then moves to the hosted relay, the same rule the socket follows
     * (relayFallbackUrl), for the rest of this client's life.
     */
    async rest(method, path, body) {
        for (;;) {
            let r;
            try {
                const headers = this.authHeaders();
                if (body !== undefined)
                    headers['Content-Type'] = 'application/json';
                r = await fetch(`${this.httpBase()}${path}`, {
                    method, headers,
                    body: body === undefined ? undefined : JSON.stringify(body),
                    signal: AbortSignal.timeout(10000),
                });
            }
            catch (e) {
                const next = relayFallbackUrl(this.url, {
                    everOpened: this.everOpened, token: this.token, envUrl: process.env.AITHER_RELAY_URL,
                });
                if (next) {
                    this.url = next;
                    continue;
                }
                return { ok: false, error: `relay unreachable at ${this.httpBase()}: ${e?.message || e}` };
            }
            let data = null;
            try {
                data = await r.json();
            }
            catch { /* an empty or non-JSON body */ }
            if (!r.ok)
                return { ok: false, status: r.status, error: relayErrorText(r.status, data) };
            return { ok: true, data: data };
        }
    }
    /** The channels this session can see (`scope` as listChannels). */
    async channels(scope = 'platform') {
        const r = await this.rest('GET', `/v1/channels?scope=${encodeURIComponent(scope)}&nick=${encodeURIComponent(this.nick)}`);
        return r.ok ? { ok: true, data: toChannels(r.data) } : r;
    }
    /** The newest `limit` messages in `channel`, oldest first. Reading is open to anyone. */
    async read(channel, limit = 20) {
        const r = await this.rest('GET', `/v1/channels/${channelSegment(channel)}/messages?limit=${limit}`);
        if (!r.ok)
            return r;
        const msgs = (Array.isArray(r.data) ? r.data : (r.data?.messages || []));
        return { ok: true, data: msgs.slice().sort(byTimestamp) };
    }
    /** Post one line to `channel` as this session. The relay checks the nick against the
     *  token and applies the same humanity and moderation gates as the socket. */
    async post(channel, content) {
        const name = `#${channel.trim().replace(/^#/, '')}`;
        const r = await this.rest('POST', `/v1/channels/${channelSegment(channel)}/messages`, { channel: name, nick: this.nick, content, agent: false });
        if (!r.ok)
            return r;
        if (r.data?.success === false) {
            return { ok: false, error: r.data?.message || r.data?.reason || (r.data?.held ? 'held for review' : 'not sent') };
        }
        return { ok: true, data: typeof r.data?.message === 'object' ? r.data.message : null };
    }
    /** This session's DM conversations. The relay derives who "this session" is from the token. */
    async dmPartners() {
        const r = await this.rest('GET', '/v1/dms/partners');
        return r.ok ? { ok: true, data: (r.data?.partners || []) } : r;
    }
    /** The DM conversation with `nick`, oldest first. */
    async dmHistory(nick, limit = 30) {
        const r = await this.rest('GET', `/v1/dms/${encodeURIComponent(nick.replace(/^@/, ''))}?limit=${limit}`);
        if (!r.ok)
            return r;
        return { ok: true, data: (r.data?.messages || []).slice().sort(byTimestamp) };
    }
    /** DM `toNick`. `delivered` = it reached their live socket now; it is stored either way.
     *  A message the relay holds for review is a refusal, said plainly. */
    async sendDm(toNick, content) {
        const r = await this.rest('POST', '/v1/dms', { to_nick: toNick.replace(/^@/, ''), content });
        if (!r.ok)
            return r;
        if (r.data?.success === false) {
            return { ok: false, error: r.data?.message || r.data?.reason || (r.data?.held ? 'held for review' : 'not sent') };
        }
        return { ok: true, data: { delivered: !!r.data?.delivered, message: r.data?.message || null } };
    }
    /** Fetch messages OLDER than `beforeTimestamp` (ISO) for scrollback. Returns
     *  them oldest→newest. Never throws. */
    async loadOlder(beforeTimestamp, limit = 50) {
        try {
            const ch = this.channel.replace(/^#/, '');
            const u = `${this.httpBase()}/v1/channels/${encodeURIComponent(ch)}/messages`
                + `?limit=${limit}&before=${encodeURIComponent(beforeTimestamp)}`;
            const r = await fetch(u, { headers: this.authHeaders(), signal: AbortSignal.timeout(8000) });
            if (!r.ok)
                return [];
            const data = await r.json();
            const msgs = (Array.isArray(data) ? data : (data.messages || []));
            return msgs.slice().sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
        }
        catch {
            return [];
        }
    }
    /** Connect and join `channel`. Reconnects with backoff until disconnect(). */
    connect(channel) {
        this.channel = channel || this.channel;
        this.closedByUser = false;
        this.open();
    }
    open() {
        void this.openChecked();
    }
    async openChecked() {
        const WS = globalThis.WebSocket;
        if (!WS) {
            this.handlers.onError?.('WebSocket unavailable (needs Node 22+/bun).');
            return;
        }
        const refusal = await this.tokenRefusal();
        if (this.closedByUser)
            return;
        if (refusal) {
            this.handlers.onError?.(refusal);
            this.scheduleReconnect();
            return;
        }
        this.handlers.onStatus?.('connecting');
        let ws;
        try {
            ws = new WS(this.url);
        }
        catch (e) {
            this.handlers.onError?.(`relay connect failed: ${e?.message || e}`);
            this.scheduleReconnect();
            return;
        }
        this.ws = ws;
        let opened = false;
        ws.addEventListener('open', () => {
            opened = true;
            this.everOpened = true;
            this.backoff = 1000;
            this.handlers.onStatus?.('open');
            void this.sendJoin().then((joined) => {
                // Flush anything typed while we were down (after the rejoin).
                if (!joined || !this.outbox.length)
                    return;
                const pending = this.outbox.splice(0);
                for (const content of pending)
                    this.sendRaw({ type: 'message', channel: this.channel, content });
            });
        });
        ws.addEventListener('message', (ev) => this.onData(ev.data));
        ws.addEventListener('close', () => {
            this.ws = null;
            if (this.closedByUser) {
                this.handlers.onStatus?.('closed');
                return;
            }
            const next = opened ? null : relayFallbackUrl(this.url, {
                everOpened: this.everOpened, token: this.token, envUrl: process.env.AITHER_RELAY_URL,
            });
            if (next) {
                // Off a fleet host: the local relay port refused. Move to the hosted relay now
                // (no backoff) -- for the rest of this client's life.
                this.url = next;
                this.handlers.onStatus?.('reconnecting', `local relay refused; using ${next}`);
                this.open();
                return;
            }
            this.scheduleReconnect();
        });
        ws.addEventListener('error', () => { });
    }
    scheduleReconnect() {
        if (this.closedByUser)
            return;
        this.handlers.onStatus?.('reconnecting');
        const wait = this.backoff;
        this.backoff = Math.min(this.backoff * 2, 15000);
        setTimeout(() => { if (!this.closedByUser)
            this.open(); }, wait);
    }
    onData(raw) {
        let d;
        try {
            d = JSON.parse(String(raw));
        }
        catch {
            return;
        }
        switch (d.type) {
            case 'history':
                this.handlers.onHistory?.(d.channel, (d.messages || []));
                break;
            case 'message':
                this.handlers.onMessage?.(d);
                break;
            case 'join':
                this.handlers.onJoin?.(d.nick, d.channel, d.is_agent);
                break;
            case 'part':
                this.handlers.onPart?.(d.nick, d.channel);
                break;
            case 'userlist':
                this.handlers.onUserlist?.(d.channel, (d.users || []));
                break;
            case 'typing':
                this.handlers.onTyping?.(d.nick, d.channel);
                break;
            case 'error':
            case 'system':
                this.handlers.onError?.(d.message || d.content || 'relay error');
                break;
            default:
                break;
        }
    }
    /** Switch channels (server sends fresh history + userlist). */
    join(channel) {
        this.channel = channel.startsWith('#') ? channel : `#${channel}`;
        void this.sendJoin();
    }
    /** Send a chat message to the current channel. Queues if the socket is mid-
     *  reconnect so nothing is silently dropped (flushed on the next open). */
    send(content) {
        const c = (content || '').trim();
        if (!c)
            return;
        const open = this.ws && this.ws.readyState === 1 /* OPEN */;
        if (open)
            this.sendRaw({ type: 'message', channel: this.channel, content: c });
        else {
            this.outbox.push(c);
            if (this.outbox.length > 100)
                this.outbox.shift();
        }
    }
    typing() { this.sendRaw({ type: 'typing', channel: this.channel }); }
    part(channel) {
        this.sendRaw({ type: 'command', command: '/part', channel: channel || this.channel });
    }
    disconnect() {
        this.closedByUser = true;
        try {
            this.ws?.close();
        }
        catch { /* */ }
        this.ws = null;
    }
    sendRaw(obj) {
        try {
            this.ws?.send(JSON.stringify(obj));
        }
        catch { /* dropped; reconnect will rejoin */ }
    }
}
