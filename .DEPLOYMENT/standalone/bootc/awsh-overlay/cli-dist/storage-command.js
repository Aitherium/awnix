/**
 * `aither storage …` / `/storage …` — the awstorage inventory control plane
 * from the CLI.
 *
 * Reads go through GenesisClient against `/api/v1/storage/*`
 * (routers/storage.py). There is no `approve`/`apply` subcommand here on
 * purpose: the router exposes no such route (a human answers a decision
 * card through /api/decisions, never through this CLI — see
 * `.AITHEROS/AWSTORAGE-DESIGN.md` N4/SIC007). `scan --local` is the one
 * subcommand that never touches the network — it spawns the standalone
 * `awstorage` scanner CLI in-place.
 */
import { COLORS } from './tui/theme.js';
import { formatTable } from './renderer.js';
import { awstorageWhoami, emptyStateLine, formatBytes, getStorageNodes, getStorageInventory, getStorageDiff, getStorageProposals, getStorageLedger, getStoragePolicy, runLocalScan, searchStorageFiles, getStorageDupes, getStorageTree, shareStoragePath, getStorageShares, } from './storage-client.js';
/**
 * Minimal flag parser shared by every storage subcommand: `--name value` when
 * the next token isn't itself a flag, else `--name` is a boolean switch.
 * Everything else is positional.
 */
export function parseStorageArgs(argv) {
    const help = argv.includes('--help') || argv.includes('-h');
    const first = argv[0] || '';
    const sub = first === '--help' || first === '-h' ? '' : first.toLowerCase();
    const rest = argv.slice(1);
    const flags = {};
    const positional = [];
    for (let i = 0; i < rest.length; i++) {
        const a = rest[i];
        if (a === '--help' || a === '-h')
            continue;
        if (a.startsWith('--')) {
            const name = a.slice(2);
            const next = rest[i + 1];
            if (next !== undefined && !next.startsWith('--') && next !== '-h') {
                flags[name] = next;
                i++;
            }
            else {
                flags[name] = true;
            }
        }
        else {
            positional.push(a);
        }
    }
    return { sub, flags, positional, help };
}
function str(v) {
    return typeof v === 'string' ? v : undefined;
}
function num(v) {
    if (typeof v !== 'string')
        return undefined;
    const n = Number(v);
    return Number.isFinite(n) ? n : undefined;
}
function bool(v) {
    if (v === undefined)
        return undefined;
    if (typeof v === 'boolean')
        return v;
    return v === 'true' || v === '1';
}
function usage() {
    console.log(`
${COLORS.accent('aither storage')} — awstorage inventory control plane (nodes, drives, proposals)

  aither storage nodes                                     which nodes have scanned, how stale
  aither storage inventory [--node N] [--root R] [--top 25] [--cls C] [--refetchable]
                                                             ranked disk consumers from the latest snapshot
  aither storage diff --node N --root R [--from-id ID] [--to-id ID]
                                                             added/removed/grown/shrunk since a prior scan
  aither storage proposals [--node N] [--status proposed|all|...]
                                                             pending/answered reclaim proposals
  aither storage ledger [--node N] [--limit 200]             what apply actually did (dry-run vs executed)
  aither storage policy                                      the effective fleet policy (read-only)
  aither storage scan --local <root>                        run the awstorage scanner HERE, no fleet needed

  Disk index (indexed files on the nodes you own):
  aither storage find <query> [--node N] [--ext pdf] [--min-bytes BYTES] [--newer DAYS] [--limit 50] [--json]
                                                             search file paths across your indexed disks
  aither storage dupes [--node N] [--min-bytes BYTES] [--limit 25] [--json]
                                                             duplicate groups; reclaimable = actionable bytes (default >= 1 MiB)
  aither storage tree [<path>] [--node N] [--depth 1] [--json]
                                                             folder sizes under a path
  aither storage share <path> [--node N] [--seal]           PROPOSE sharing a node path (always a decision card;
                                                             --node defaults to awstorage whoami)
  aither storage shares [--json]                            shares you have proposed or published

Reads hit Genesis's /api/v1/storage/* — there is no approve/apply subcommand: a
destructive proposal (and a share of a platform disk) is answered as a decision
card by a human, never from here.
`);
}
function printFailure(r, label) {
    const code = r.status ?? 0;
    if (code === 0) {
        console.error(COLORS.error(`  storage ${label}: cannot reach Genesis — ${r.error}`));
    }
    else if (code === 401 || code === 403) {
        console.error(COLORS.error(`  storage ${label}: not authorized (${code}) — ${r.error}`));
    }
    else if (code === 503) {
        console.error(COLORS.error(`  storage ${label}: awstorage unavailable (503) — ${r.error}`));
    }
    else {
        console.error(COLORS.error(`  storage ${label}: HTTP ${code} — ${r.error}`));
    }
    return 1;
}
async function handleNodes(client) {
    const r = await getStorageNodes(client);
    if (!r.ok)
        return printFailure(r, 'nodes');
    const nodes = r.data?.nodes || [];
    if (!nodes.length) {
        console.log(COLORS.muted('  no storage nodes have reported yet'));
        return 0;
    }
    console.log(COLORS.accent(`\n  Storage Nodes  (${nodes.length}, ${formatBytes(r.data?.total_bytes)} total)\n`));
    const rows = nodes.map((n) => [
        n.node_id ?? '?',
        formatBytes(n.bytes),
        n.latest ?? '-',
        n.age_seconds != null ? `${Math.round(n.age_seconds / 60)}m` : '?',
        n.is_stale ? COLORS.warn('stale') : COLORS.success('fresh'),
    ]);
    console.log(formatTable(['NODE', 'BYTES', 'LATEST SCAN', 'AGE', 'STATUS'], rows));
    console.log();
    return 0;
}
async function handleInventory(client, flags) {
    const r = await getStorageInventory(client, {
        node: str(flags.node),
        root: str(flags.root),
        cls: str(flags.cls),
        refetchable: bool(flags.refetchable),
        top: num(flags.top) ?? 25,
    });
    if (!r.ok)
        return printFailure(r, 'inventory');
    const trees = r.data?.trees || [];
    const summary = r.data?.summary || {};
    console.log(COLORS.accent(`\n  Inventory  snapshot ${r.data?.snapshot_id ?? '?'}` +
        (summary.total_bytes != null ? `  (${formatBytes(summary.total_bytes)} total)` : '')));
    if (!trees.length) {
        console.log(COLORS.muted('  (no ranked entries — empty snapshot, or the filter matched nothing)\n'));
        return 0;
    }
    const rows = trees.map((t) => [
        formatBytes(t.size_bytes ?? t.bytes ?? t.total_bytes),
        t.category ?? t.cls ?? t.classification ?? '?',
        t.refetchable ? COLORS.success('yes') : COLORS.muted('no'),
        String(t.path ?? t.root ?? '?'),
    ]);
    console.log(formatTable(['BYTES', 'CATEGORY', 'REFETCH', 'PATH'], rows));
    console.log();
    return 0;
}
async function handleDiff(client, flags) {
    const node = str(flags.node);
    const root = str(flags.root);
    if (!node || !root) {
        console.error(COLORS.warn('  usage: aither storage diff --node <id> --root <path> [--from-id N] [--to-id N]'));
        return 2;
    }
    const r = await getStorageDiff(client, {
        node,
        root,
        fromId: num(flags['from-id']),
        toId: num(flags['to-id']),
        minDelta: num(flags['min-delta']),
    });
    if (!r.ok)
        return printFailure(r, 'diff');
    const d = r.data || {};
    const added = d.added || [];
    const removed = d.removed || [];
    const grown = d.grown || [];
    const shrunk = d.shrunk || [];
    console.log(COLORS.accent(`\n  Diff ${node}:${root}  +${added.length} -${removed.length} grown ${grown.length} shrunk ${shrunk.length}` +
        (d.summary?.either_truncated ? COLORS.warn('  (bounded scan — incomplete)') : '')));
    const rows = [];
    for (const e of added)
        rows.push([COLORS.success('added'), formatBytes(e.bytes ?? e.delta), String(e.path ?? '?')]);
    for (const e of removed)
        rows.push([COLORS.error('removed'), formatBytes(e.bytes ?? Math.abs(e.delta ?? 0)), String(e.path ?? '?')]);
    for (const e of grown)
        rows.push([COLORS.warn('grown'), `+${formatBytes(e.delta)}`, String(e.path ?? '?')]);
    for (const e of shrunk)
        rows.push([COLORS.accent('shrunk'), formatBytes(e.delta), String(e.path ?? '?')]);
    if (!rows.length) {
        console.log(COLORS.muted('  no changes between the two snapshots\n'));
        return 0;
    }
    console.log(formatTable(['KIND', 'DELTA', 'PATH'], rows));
    console.log();
    return 0;
}
async function handleProposals(client, flags) {
    const r = await getStorageProposals(client, {
        node: str(flags.node),
        status: str(flags.status),
        limit: num(flags.limit),
    });
    if (!r.ok)
        return printFailure(r, 'proposals');
    const rows = r.data?.proposals || [];
    console.log(COLORS.accent(`\n  Proposals  (${r.data?.count ?? rows.length}, ${formatBytes(r.data?.bytes)} total` +
        (r.data?.auto_bytes ? `, ${formatBytes(r.data.auto_bytes)} auto-applicable` : '') + ')'));
    if (!rows.length) {
        console.log(COLORS.muted('  none — nothing is waiting on a decision\n'));
        return 0;
    }
    const table = rows.map((p) => [
        String(p.id ?? p.proposal_id ?? '?'),
        p.status ?? '?',
        p.cls ?? p.class ?? '?',
        p.node ?? '?',
        formatBytes(p.bytes),
        String(p.path ?? (Array.isArray(p.paths) ? p.paths[0] : '') ?? '-'),
    ]);
    console.log(formatTable(['ID', 'STATUS', 'CLASS', 'NODE', 'BYTES', 'PATH'], table));
    console.log(COLORS.muted('\n  no approve here — answer the raised card via /decisions\n'));
    return 0;
}
async function handleLedger(client, flags) {
    const r = await getStorageLedger(client, { node: str(flags.node), limit: num(flags.limit) });
    if (!r.ok)
        return printFailure(r, 'ledger');
    const rows = r.data?.ledger || [];
    console.log(COLORS.accent(`\n  Ledger  (${r.data?.count ?? rows.length} row(s))`));
    if (!rows.length) {
        console.log(COLORS.muted('  empty — nothing has been applied yet\n'));
        return 0;
    }
    const table = rows.map((row) => [
        row.at ?? row.timestamp ?? '?',
        row.node ?? '?',
        row.action ?? '?',
        row.outcome === 'dry-run' ? COLORS.muted('dry-run') : COLORS.success('executed'),
        row.result ?? row.outcome ?? '?',
        formatBytes(row.bytes),
        String(row.path ?? '-'),
    ]);
    console.log(formatTable(['AT', 'NODE', 'ACTION', 'MODE', 'RESULT', 'BYTES', 'PATH'], table));
    console.log();
    return 0;
}
async function handlePolicy(client) {
    const r = await getStoragePolicy(client);
    if (!r.ok)
        return printFailure(r, 'policy');
    console.log(COLORS.accent(`\n  Effective storage policy  (${r.data?.path ?? '(package default)'})\n`));
    console.log(JSON.stringify(r.data?.policy ?? r.data, null, 2));
    console.log();
    return 0;
}
async function handleScan(flags, positional) {
    const root = str(flags.local) || positional[0];
    if (!flags.local && !root) {
        console.error(COLORS.warn('  usage: aither storage scan --local <root>'));
        console.error(COLORS.muted('  (fleet-side scans are raised by the host steward, not this CLI)'));
        return 2;
    }
    if (!root) {
        console.error(COLORS.warn('  usage: aither storage scan --local <root>'));
        return 2;
    }
    const res = await runLocalScan(root);
    if (!res.ok) {
        console.error(COLORS.error(`  local scan failed: ${res.error}`));
        return 1;
    }
    const snap = res.snapshot || {};
    const trees = snap.trees || [];
    console.log(COLORS.accent(`\n  Local scan  ${root}  (${trees.length} tree(s), truncated=${snap.truncated ?? '?'})\n`));
    if (!trees.length) {
        console.log(COLORS.muted('  no entries returned\n'));
        return 0;
    }
    const top = [...trees]
        .sort((a, b) => (b.bytes ?? 0) - (a.bytes ?? 0))
        .slice(0, 25);
    const rows = top.map((t) => [formatBytes(t.bytes), t.cls ?? '?', String(t.path ?? '?')]);
    console.log(formatTable(['BYTES', 'CATEGORY', 'PATH'], rows));
    console.log(COLORS.muted('\n  (local scan only — not pushed to Genesis; run `awstorage push` for that)\n'));
    return 0;
}
/* ── Disk index: find / dupes / tree / share ─────────────────────────────── */
function fmtMtime(m) {
    if (m === null || m === undefined || m === '')
        return '-';
    if (typeof m === 'string')
        return m.slice(0, 16);
    // Accept seconds or milliseconds since epoch.
    const ms = m > 1e12 ? m : m * 1000;
    const d = new Date(ms);
    return Number.isNaN(d.getTime()) ? '-' : d.toISOString().slice(0, 16).replace('T', ' ');
}
/** Pure: table rows for a files search page. */
export function fileHitRows(items) {
    return items.map((f) => [
        f.node ?? '?',
        formatBytes(f.bytes ?? f.size),
        fmtMtime(f.mtime),
        String(f.path ?? '?'),
    ]);
}
/** Pure: one row per duplicate group, largest waste first. */
export function dupeRows(groups) {
    return [...groups]
        .sort((a, b) => (b.wasted_bytes ?? 0) - (a.wasted_bytes ?? 0))
        .map((g) => {
        const paths = g.paths || [];
        const first = paths[0];
        const extra = (g.count ?? paths.length) - 1;
        const more = extra > 0 ? `  (+${extra} more${g.paths_truncated ? ', truncated' : ''})` : '';
        return [
            formatBytes(g.actionable_bytes ?? 0),
            String(g.count ?? paths.length),
            formatBytes(g.bytes ?? g.size),
            String(g.sha256 ?? '').slice(0, 12),
            first ? `${first.node}:${first.path}${more}` : '-',
        ];
    });
}
/** Pure: tree children, largest first. */
export function treeRows(children) {
    return [...children]
        .sort((a, b) => (b.bytes ?? 0) - (a.bytes ?? 0))
        .map((c) => [
        c.kind === 'dir' ? `${c.name}/` : c.name,
        formatBytes(c.bytes),
        c.files != null ? String(c.files) : '-',
        fmtMtime(c.newest_mtime),
    ]);
}
async function handleFind(client, flags, positional) {
    const q = positional.join(' ').trim() || str(flags.q);
    if (!q) {
        console.error(COLORS.warn('  usage: aither storage find <query> [--node N] [--ext E] [--min-bytes B] [--newer DAYS]'));
        return 2;
    }
    const r = await searchStorageFiles(client, {
        q,
        node: str(flags.node),
        ext: str(flags.ext),
        minBytes: num(flags['min-bytes'] ?? flags['min-size']),
        newerDays: num(flags.newer),
        limit: num(flags.limit) ?? 50,
        cursor: str(flags.cursor),
    });
    if (!r.ok)
        return printFailure(r, 'find');
    if (flags.json) {
        console.log(JSON.stringify(r.data, null, 2));
        return 0;
    }
    const items = r.data?.items || [];
    console.log(COLORS.accent(`\n  Files matching "${q}"  (${items.length}${r.data?.next_cursor ? '+' : ''})\n`));
    if (!items.length) {
        console.log(COLORS.muted(`  ${emptyStateLine(r.data, 'indexed file matched')}\n`));
        return 0;
    }
    if (r.data?.stale)
        console.log(COLORS.warn(`  ${emptyStateLine({ stale: true }, 'recent files')}`));
    if (r.data?.partial)
        console.log(COLORS.warn('  partial: more files matched than were scanned -- narrow the query'));
    console.log(formatTable(['NODE', 'SIZE', 'MODIFIED', 'PATH'], fileHitRows(items)));
    if (r.data?.next_cursor) {
        console.log(COLORS.muted(`\n  more: aither storage find ${JSON.stringify(q)} --cursor ${r.data.next_cursor}`));
    }
    console.log();
    return 0;
}
async function handleDupes(client, flags) {
    const r = await getStorageDupes(client, {
        node: str(flags.node),
        minBytes: num(flags['min-bytes'] ?? flags['min-size']),
        limit: num(flags.limit) ?? 25,
    });
    if (!r.ok)
        return printFailure(r, 'dupes');
    if (flags.json) {
        console.log(JSON.stringify(r.data, null, 2));
        return 0;
    }
    const groups = r.data?.groups || [];
    const reclaim = groups.reduce((a, g) => a + (g.actionable_bytes ?? 0), 0);
    console.log(COLORS.accent(`\n  Duplicate groups  (${groups.length}, ${formatBytes(reclaim)} reclaimable, ` +
        `${formatBytes(r.data?.total_wasted_bytes)} duplicated)\n`));
    if (!groups.length) {
        console.log(COLORS.muted(`  ${emptyStateLine(r.data, 'duplicate content in the indexed files')}\n`));
        return 0;
    }
    console.log(formatTable(['RECLAIMABLE', 'COPIES', 'SIZE', 'SHA256', 'FIRST PATH'], dupeRows(groups)));
    console.log(COLORS.muted('\n  reclaiming a group is a proposal + decision card (Disk Explorer or /workspace/storage)\n'));
    return 0;
}
async function handleTree(client, flags, positional) {
    const path = positional[0] || str(flags.path);
    const r = await getStorageTree(client, { node: str(flags.node), path, depth: num(flags.depth) });
    if (!r.ok)
        return printFailure(r, 'tree');
    if (flags.json) {
        console.log(JSON.stringify(r.data, null, 2));
        return 0;
    }
    const children = r.data?.children || [];
    const noun = children.length === 1 ? 'entry' : 'entries';
    console.log(COLORS.accent(`\n  ${r.data?.path || path || '/'}  (${children.length} ${noun})\n`));
    if (!children.length) {
        console.log(COLORS.muted(`  ${emptyStateLine(r.data, 'entries in this folder')}\n`));
        return 0;
    }
    console.log(formatTable(['NAME', 'BYTES', 'FILES', 'NEWEST'], treeRows(children)));
    if (r.data?.truncated)
        console.log(COLORS.warn('  more entries than shown (truncated)'));
    console.log();
    return 0;
}
async function handleShare(client, flags, positional) {
    const path = positional[0] || str(flags.path);
    // `awstorage whoami` order (env AWSTORAGE_NODE, ~/.aither/node-id, hostname) when
    // --node is omitted -- never a bare hostname guess, and never an authorization claim.
    const who = awstorageWhoami();
    const node = str(flags.node) || who.node;
    if (!path || !node) {
        console.error(COLORS.warn('  usage: aither storage share <path> [--node <id>] [--seal]'));
        return 2;
    }
    if (!str(flags.node))
        console.log(COLORS.muted(`  node ${node} (from ${who.source}; pass --node to pick another)`));
    const r = await shareStoragePath(client, { node, path, seal: flags.seal ? true : undefined });
    if (!r.ok)
        return printFailure(r, 'share');
    const d = r.data || {};
    const id = d.proposal_id ?? d.id ?? '?';
    console.log(COLORS.accent(`\n  Share proposed  ${node}:${path}`));
    console.log(`  proposal ${id}  status ${d.status ?? 'proposed'}`);
    if (d.handle || d.fetch_handle)
        console.log(`  handle   ${d.handle ?? d.fetch_handle}`);
    if (d.card_id || d.decision_id) {
        console.log(COLORS.muted(`  waiting on decision card ${d.card_id ?? d.decision_id} — answer it in /decisions`));
    }
    console.log(COLORS.muted('  recipients, expiry and revoke: aitherium.com/share'));
    console.log();
    return 0;
}
async function handleShares(client, flags) {
    const r = await getStorageShares(client);
    if (!r.ok)
        return printFailure(r, 'shares');
    if (flags.json) {
        console.log(JSON.stringify(r.data, null, 2));
        return 0;
    }
    const rows = r.data?.shares || r.data?.items || [];
    console.log(COLORS.accent(`\n  Shares  (${rows.length})\n`));
    if (!rows.length) {
        console.log(COLORS.muted('  none yet\n'));
        return 0;
    }
    const table = rows.map((s) => [
        String(s.id ?? s.proposal_id ?? '?'),
        s.status ?? '?',
        s.node ?? '?',
        String(s.path ?? '-'),
        String(s.handle ?? s.fetch_handle ?? '-'),
    ]);
    console.log(formatTable(['ID', 'STATUS', 'NODE', 'PATH', 'HANDLE'], table));
    console.log();
    return 0;
}
/**
 * Entry point for both `aither storage …` (main.ts interception) and the
 * `/storage …` REPL builtin (commands.ts, tokenized with parseQuotedArgs).
 * Returns an exit-style code: 0 ok, 1 the request failed, 2 a usage error —
 * never 0 on silence.
 */
export async function runStorageCommand(argv, client) {
    const parsed = parseStorageArgs(argv);
    if (parsed.help || !parsed.sub) {
        usage();
        return parsed.sub ? 0 : 2;
    }
    switch (parsed.sub) {
        case 'nodes':
            return handleNodes(client);
        case 'inventory':
            return handleInventory(client, parsed.flags);
        case 'diff':
            return handleDiff(client, parsed.flags);
        case 'proposals':
            return handleProposals(client, parsed.flags);
        case 'ledger':
            return handleLedger(client, parsed.flags);
        case 'policy':
            return handlePolicy(client);
        case 'scan':
            return handleScan(parsed.flags, parsed.positional);
        case 'find':
        case 'search':
            return handleFind(client, parsed.flags, parsed.positional);
        case 'dupes':
            return handleDupes(client, parsed.flags);
        case 'tree':
            return handleTree(client, parsed.flags, parsed.positional);
        case 'share':
            return handleShare(client, parsed.flags, parsed.positional);
        case 'shares':
            return handleShares(client, parsed.flags);
        default:
            console.error(COLORS.warn(`  unknown storage subcommand: ${parsed.sub}`));
            usage();
            return 2;
    }
}
