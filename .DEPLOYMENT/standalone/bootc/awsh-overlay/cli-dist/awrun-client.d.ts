/**
 * `aither awrun …` — job/run-queue control from the shell, over the SAME
 * harness daemon `aither harness` already uses.
 *
 * awrun itself (AitherOS/packages/awrun) is a local, filesystem-backed
 * priority queue for agentic runs and ad-hoc CI/AWS-runner-pool builds — it
 * is not a networked service. Routing it through the harness daemon (rather
 * than shelling `awrun` directly from this Node process) is what makes it
 * reachable the SAME way a dev sandbox is: from your own machine over
 * loopback, or from anywhere through AITHER_HARNESS_URL and the tunnel —
 * one client, one auth story, no separate install/auth path for the queue.
 *
 * Reuses harness-client's daemonUrl/daemonToken/api rather than a second
 * copy of the same daemon-auth resolution — see the comment there.
 */
/** Returns a process exit code. Never throws — the caller is a CLI entrypoint. */
export declare function runAwrunCommand(args: string[]): Promise<number>;
