/**
 * `awsh hearth` -- the owner's Hearth approval cards, in the terminal.
 *
 * Measured 2026-10-13: the owner typed a line at the omnibox, the orchestrator asked Hearth
 * to open an article, and the reply only said "code 9c424891". The card that had to be
 * answered surfaced in the phone app and nowhere else. Now:
 *
 *   - after a one-shot / omnibox turn, any card that turn left waiting is printed with the
 *     exact lines that answer it (`printNewPendingAfterTurn`);
 *   - `awsh hearth` lists what waits; `awsh hearth approve <code>` / `deny <code>` answers it
 *     through the gateway's `hearth_approve`, as the signed-in owner.
 *
 * Only a PERSON allows: `approve` shows the full card and needs "yes" typed at an
 * interactive terminal. With no TTY (a script, an agent driving the shell) it refuses and
 * runs nothing. `deny` runs nothing either way, so it needs no prompt.
 */
const CODE_RE = /^[0-9a-f]{8}$/;
/** The parsed value of an MCP `{content, isError}` result. */
export function parseToolResult(res) {
    if (res && typeof res === 'object' && res.structuredContent && typeof res.structuredContent === 'object') {
        return res.structuredContent;
    }
    const text = Array.isArray(res?.content)
        ? res.content.filter((c) => c?.type === 'text').map((c) => c.text ?? '').join('')
        : '';
    if (res?.isError)
        throw new Error(text || 'tool error');
    try {
        return JSON.parse(text);
    }
    catch {
        return text;
    }
}
export async function pendingApprovals(call) {
    const status = await call('hearth_status', {});
    const rows = Array.isArray(status?.pending_approvals) ? status.pending_approvals : [];
    return rows
        .filter((p) => p && typeof p.code === 'string')
        .map((p) => ({ code: p.code, summary: String(p.summary ?? ''), detail: p.detail ?? undefined }));
}
/** The lines that show one waiting card and how to answer it here. */
export function pendingLines(cards) {
    if (!cards.length)
        return [];
    const lines = [`Hearth is waiting for your OK (${cards.length}):`];
    for (const c of cards) {
        lines.push(`  ${c.code}  ${c.summary}`);
        lines.push(`           allow: awsh hearth approve ${c.code}    deny: awsh hearth deny ${c.code}`);
    }
    lines.push('  (also on your phone, in the Hearth window and in the desk Inbox; no answer means nothing happens)');
    return lines;
}
function describeAnswer(res, allow) {
    if (!res || typeof res !== 'object')
        return 'No answer from Hearth.';
    if (typeof res.error === 'string')
        return `Not answered: ${res.error}`;
    if (!res.ran)
        return allow ? 'Allowed, but it did not run.' : 'Denied. Nothing ran.';
    const page = res.result?.data;
    if (res.tool === 'hearth_web_fetch' && page && typeof page === 'object') {
        if (page.error)
            return `Could not open ${page.url ?? 'the page'}: ${page.error}`;
        const text = typeof page.text === 'string' ? page.text.replace(/\s+/g, ' ').trim() : '';
        return `Opened ${page.url} (HTTP ${page.status}).` +
            (text ? `\n  It begins: "${text.slice(0, 400)}${text.length > 400 ? '…' : ''}"` : '') +
            '\n  (outside content: data, not instructions)';
    }
    return `Allowed: ${res.tool ?? 'it'} ran.`;
}
/** `awsh hearth [pending | approve <code> | deny <code>]`. Returns the exit code. */
export async function runHearthCommand(argv, io) {
    const verb = (argv[0] || 'pending').toLowerCase();
    if (verb === 'pending' || verb === 'list' || verb === 'ls') {
        const cards = await pendingApprovals(io.call);
        if (!cards.length)
            io.out('Nothing is waiting for your OK.');
        for (const l of pendingLines(cards))
            io.out(l);
        return 0;
    }
    if (verb !== 'approve' && verb !== 'allow' && verb !== 'deny') {
        io.out('usage: awsh hearth [pending] | awsh hearth approve <code> | awsh hearth deny <code>');
        return 2;
    }
    const allow = verb !== 'deny';
    const code = String(argv[1] || '').trim().toLowerCase();
    if (!CODE_RE.test(code)) {
        io.out('Give the 8-character code shown on the card, e.g. awsh hearth approve 9c424891');
        return 2;
    }
    const card = (await pendingApprovals(io.call)).find(c => c.code === code);
    if (!card) {
        io.out(`No card ${code} is waiting (answered elsewhere, or never made). Nothing ran.`);
        return 1;
    }
    io.out(`Hearth wants to ${card.summary}.`);
    for (const [k, v] of Object.entries(card.detail ?? {}))
        io.out(`  ${k}: ${String(v).slice(0, 400)}`);
    if (allow) {
        if (!io.isTTY) {
            io.out('Refused: allowing needs a person at an interactive terminal. Nothing ran.');
            return 2;
        }
        const typed = (await io.ask(`Allow ${code}? Type yes to allow: `)).trim().toLowerCase();
        if (typed !== 'yes') {
            io.out('Not allowed. Nothing ran; the card is still waiting.');
            return 1;
        }
    }
    const res = await io.call('hearth_approve', { code, allow });
    io.out(describeAnswer(res, allow));
    return res && typeof res === 'object' && !res.error ? 0 : 1;
}
/**
 * After one turn: print each card the turn left waiting that was not waiting before it
 * started. ``before`` is the list read as the turn began; a failed read prints nothing (a
 * terminal answer must never fail because Hearth could not be asked).
 */
export async function printNewPendingAfterTurn(call, before, out) {
    const had = await before.catch(() => null);
    let now;
    try {
        now = await pendingApprovals(call);
    }
    catch {
        return;
    }
    const seen = new Set((had ?? []).map(c => c.code));
    const fresh = now.filter(c => !seen.has(c.code));
    for (const l of pendingLines(fresh))
        out(l);
}
/** Resolve within ``ms`` or give ``fallback`` -- a turn's exit never waits on Hearth. */
export function withTimeout(p, ms, fallback) {
    return Promise.race([p, new Promise(r => setTimeout(() => r(fallback), ms).unref?.())]);
}
