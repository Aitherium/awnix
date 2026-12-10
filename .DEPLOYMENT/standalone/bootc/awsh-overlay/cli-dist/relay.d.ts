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
import { type GuardEnv } from './credential-guard.js';
export interface RelayMessage {
    channel: string;
    nick: string;
    content: string;
    agent?: boolean;
    timestamp?: number | string;
    id?: string;
}
export interface RelayUser {
    nick: string;
    is_agent?: boolean;
    status?: string;
}
export type RelayStatus = 'connecting' | 'open' | 'reconnecting' | 'closed';
export interface RelayHandlers {
    onStatus?: (status: RelayStatus, detail?: string) => void;
    onHistory?: (channel: string, messages: RelayMessage[]) => void;
    onMessage?: (msg: RelayMessage) => void;
    onJoin?: (nick: string, channel: string, isAgent?: boolean) => void;
    onPart?: (nick: string, channel: string) => void;
    onUserlist?: (channel: string, users: RelayUser[]) => void;
    onTyping?: (nick: string, channel: string) => void;
    onError?: (message: string) => void;
}
export interface RelayChannel {
    name: string;
    topic?: string;
    mode?: string;
    user_count?: number;
}
/** One direct message as the relay stores it (AitherRelay `DirectMessage`). */
export interface RelayDm {
    id?: string;
    from_nick: string;
    to_nick: string;
    content: string;
    timestamp?: string;
    agent?: boolean;
}
/** One DM conversation (GET /v1/dms/partners): who, whether they are on, the last line. */
export interface RelayDmPartner {
    nick: string;
    online?: boolean;
    last_message?: RelayDm | null;
}
/** A REST call's outcome: the parsed body, or why it failed in the relay's own words. */
export type RelayResult<T> = {
    ok: true;
    data: T;
} | {
    ok: false;
    status?: number;
    error: string;
};
/** A channel as one path segment: '#ops' and 'ops' both name #ops ('#' would end the path). */
export declare function channelSegment(channel: string): string;
/** The relay's refusal as one line (pure): FastAPI `detail` (a string, or 422's list). */
export declare function relayErrorText(status: number, body: any): string;
/** CommunicationCore's relay on a fleet host: root-mounted on 8205, TLS-only (the
 *  shell sets NODE_TLS_REJECT_UNAUTHORIZED=0 for its self-signed cert). */
export declare const LOCAL_RELAY_URL = "wss://127.0.0.1:8205/ws/chat";
/** The hosted relay socket (measured 2026-10-02: wss://relay.aitherium.com/ws/chat
 *  answers 101; irc.aitherium.com answers 502). */
export declare const HOSTED_RELAY_URL = "wss://relay.aitherium.com/ws/chat";
/** Resolve the relay WS URL: AITHER_RELAY_URL override, else local CommunicationCore.
 *  Off a fleet host the local port refuses; RelayClient then moves a signed-in
 *  session to HOSTED_RELAY_URL (see relayFallbackUrl). */
export declare function resolveRelayUrl(): string;
/**
 * Pure: where to reconnect after a socket closed. Returns the hosted relay URL only
 * when ALL hold: the socket never opened (the port refused, not a dropped session),
 * the URL is the local default, AITHER_RELAY_URL is unset (an explicit choice always
 * wins), and the session is signed in (the hosted relay resolves identity from the
 * token). Otherwise null: retry the same URL.
 */
export declare function relayFallbackUrl(currentUrl: string, opts: {
    everOpened: boolean;
    token?: string;
    envUrl?: string;
}): string | null;
export declare class RelayClient {
    private ws;
    private url;
    private everOpened;
    private readonly token?;
    readonly nick: string;
    private channel;
    private readonly handlers;
    private closedByUser;
    private backoff;
    private outbox;
    private readonly guardEnv?;
    constructor(opts: {
        url?: string;
        token?: string;
        nick: string;
        handlers: RelayHandlers;
        guardEnv?: GuardEnv;
    });
    get currentChannel(): string;
    /** Join payload. When authenticated, OMIT the requested nick — the relay
     *  rejects a join whose nick doesn't match the token's identity nick. Letting
     *  the server pick the identity nick avoids that hard failure. Anonymous
     *  sessions send their chosen nick. */
    private joinPayload;
    /** Why the account token must not go to this.url (a port on this machine another
     *  local account holds -- the local relay is a well-known port), or null. */
    private tokenRefusal;
    /** Send the join -- re-checking the listener right before the token leaves. */
    private sendJoin;
    /** HTTP base for the relay REST API (derive from the ws url). */
    private httpBase;
    private authHeaders;
    /** List channels via REST for the picker. `scope` selects platform (default —
     *  public + the channels you can access, including workspace channels you're a
     *  member of), 'community', or 'workspace:<slug>'. Anonymous sessions get the
     *  public global/platform channels. Never throws. */
    listChannels(scope?: string): Promise<RelayChannel[]>;
    /**
     * One REST call that says why it failed -- the picker helpers above swallow errors,
     * a one-shot `awsh relay` / `/dm` must not. Off a fleet host the local relay refuses:
     * a signed-in session then moves to the hosted relay, the same rule the socket follows
     * (relayFallbackUrl), for the rest of this client's life.
     */
    private rest;
    /** The channels this session can see (`scope` as listChannels). */
    channels(scope?: string): Promise<RelayResult<RelayChannel[]>>;
    /** The newest `limit` messages in `channel`, oldest first. Reading is open to anyone. */
    read(channel: string, limit?: number): Promise<RelayResult<RelayMessage[]>>;
    /** Post one line to `channel` as this session. The relay checks the nick against the
     *  token and applies the same humanity and moderation gates as the socket. */
    post(channel: string, content: string): Promise<RelayResult<RelayMessage | null>>;
    /** This session's DM conversations. The relay derives who "this session" is from the token. */
    dmPartners(): Promise<RelayResult<RelayDmPartner[]>>;
    /** The DM conversation with `nick`, oldest first. */
    dmHistory(nick: string, limit?: number): Promise<RelayResult<RelayDm[]>>;
    /** DM `toNick`. `delivered` = it reached their live socket now; it is stored either way.
     *  A message the relay holds for review is a refusal, said plainly. */
    sendDm(toNick: string, content: string): Promise<RelayResult<{
        delivered: boolean;
        message: RelayDm | null;
    }>>;
    /** Fetch messages OLDER than `beforeTimestamp` (ISO) for scrollback. Returns
     *  them oldest→newest. Never throws. */
    loadOlder(beforeTimestamp: string, limit?: number): Promise<RelayMessage[]>;
    /** Connect and join `channel`. Reconnects with backoff until disconnect(). */
    connect(channel: string): void;
    private open;
    private openChecked;
    private scheduleReconnect;
    private onData;
    /** Switch channels (server sends fresh history + userlist). */
    join(channel: string): void;
    /** Send a chat message to the current channel. Queues if the socket is mid-
     *  reconnect so nothing is silently dropped (flushed on the next open). */
    send(content: string): void;
    typing(): void;
    part(channel?: string): void;
    disconnect(): void;
    private sendRaw;
}
