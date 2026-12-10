/**
 * think-filter.ts — strip <think>…</think> from a token STREAM.
 *
 * WHY THIS IS ITS OWN FILE. Reasoning models emit chain-of-thought inline in
 * `content`. The buffered path can strip it with one regex; the streaming path
 * cannot, because a tag arrives SPLIT across SSE chunks ("<thi" then "nk>")
 * often enough that a per-chunk regex leaks the opening tag and then the whole
 * body. Both paths must agree, or what the user sees depends on whether the
 * gateway happened to stream — gateway internals leaking into the answer.
 *
 * The first version of this lived inline in client.ts as ad-hoc index maths. It
 * was wrong twice in a row: it discarded a partial CLOSING tag (so the block
 * never closed and the real answer was swallowed — silence instead of a reply),
 * and its partial-OPENING-tag guard held back ordinary text forever, because
 * `'<think>'.startsWith('')` is true and the empty string matched every tail.
 * Both were found by tests, not by reading it. Hence: one small pure unit with
 * an explicit contract.
 *
 * The rule for a partial tag is the same in both directions and is the whole
 * trick: hold back only the LONGEST SUFFIX of the buffer that is a PROPER
 * PREFIX of the tag. Anything shorter leaks a tag; anything longer stalls real
 * text.
 */
/**
 * Length of the longest suffix of `s` that is a proper prefix of `tag`.
 * Returns 0 when no suffix could begin the tag — the common case, where the
 * whole buffer is safe to emit.
 */
export declare function partialTagTail(s: string, tag: string): number;
/** Stateful across chunks. One instance per stream. */
export declare class ThinkFilter {
    private buf;
    private inThink;
    private emitted;
    /** Reasoning we dropped. Kept ONLY so a reply that was entirely reasoning
     *  can still say something at flush() -- see the note there. */
    private dropped;
    /** Feed one chunk; get back the text that is safe to show now. */
    push(chunk: string): string;
    /**
     * Anything still owed at end-of-stream.
     *
     * Two cases, and the second is the important one:
     *  - a held-back partial tag that turned out to be ordinary text;
     *  - a reply that was ENTIRELY reasoning. Emitting nothing there reads as
     *    "it didn't answer" rather than "it answered oddly", so the reasoning is
     *    shown instead. Never trade a messy answer for no answer.
     */
    flush(): string;
}
