/**
 * `/relay read|send|channels` and `/dm` -- relay chat that runs ONCE and returns: one-shot
 * `awsh relay ...` / `awsh dm ...` for scripts and agents, and the same verbs from inside
 * either shell. Live chat is unchanged: `/relay [#channel]` in the TUI or the readline REPL
 * still joins and streams over the socket (relay.ts).
 *
 *   relay channels [scope]        the channels you can see (platform | community | workspace:<slug>)
 *   relay read <channel> [n]      the newest n messages, oldest first (default 20)
 *   relay send <channel> <text>   post one line as you
 *   relay dm ...                  the same as /dm
 *
 * The '#' is optional: an unquoted `#ops` on a bash or PowerShell command line is a
 * comment, so `awsh relay read ops` is the spelling that survives a shell.
 *   dm                            your DM conversations, with the last line of each
 *   dm <nick>                     the conversation with nick
 *   dm <nick> <text>              DM nick
 *
 * Before 2026-10-28 the shell could join a channel and type into it, and nothing else: no
 * DMs at all, and `awsh relay ...` fell through to a chat turn. The relay derives WHO you
 * are from your sign-in token, so sending and DMs need `awsh login`; reading a channel is
 * open, as it is on the web. A refusal is the relay's own words -- nothing is retried under
 * another nick.
 */
import type { RelayChannel, RelayDm, RelayDmPartner, RelayMessage, RelayResult } from './relay.js';
/** The `/relay` verbs that run once instead of joining live chat. */
export declare const RELAY_ONESHOT_VERBS: ReadonlySet<string>;
/** True when `/relay <args>` names a verb that runs once (`channels` only outside live chat). */
export declare function isRelayOneShot(args: string, inLiveChat?: boolean): boolean;
/** The slice of RelayClient these verbs use (structural, so tests pass a plain fake). */
export interface RelayRest {
    channels(scope?: string): Promise<RelayResult<RelayChannel[]>>;
    read(channel: string, limit?: number): Promise<RelayResult<RelayMessage[]>>;
    post(channel: string, content: string): Promise<RelayResult<RelayMessage | null>>;
    dmPartners(): Promise<RelayResult<RelayDmPartner[]>>;
    dmHistory(nick: string, limit?: number): Promise<RelayResult<RelayDm[]>>;
    sendDm(toNick: string, content: string): Promise<RelayResult<{
        delivered: boolean;
        message: RelayDm | null;
    }>>;
}
export interface RelayCommandDeps {
    relay: RelayRest;
    /** A sign-in token is present (the relay checks it; this only spares a doomed call). */
    signedIn: boolean;
    out: (line: string) => void;
}
/** What a verb did: ok, or the one line that says why not (the caller raises it). */
export type RelayOutcome = {
    ok: true;
} | {
    ok: false;
    error: string;
};
export declare const RELAY_USAGE = "usage: /relay channels [scope] | read <channel> [n] | send <channel> <text> | dm [<nick> [text]]  (# optional)";
export declare const DM_USAGE = "usage: /dm  |  /dm <nick>  |  /dm <nick> <text>";
/** One channel line (pure): time, nick (agents as @nick), content. */
export declare function formatChannelLine(m: RelayMessage): string;
/** One DM line (pure). */
export declare function formatDmLine(m: RelayDm): string;
/** One conversation row (pure): online dot, nick, the last line cut to fit. */
export declare function formatPartnerLine(p: RelayDmPartner): string;
/** `/dm [<nick> [text...]]`. */
export declare function runDmCommand(argv: string[], d: RelayCommandDeps): Promise<RelayOutcome>;
/** `/relay channels|read|send|dm ...` (the verbs that run once). */
export declare function runRelayCommand(argv: string[], d: RelayCommandDeps): Promise<RelayOutcome>;
