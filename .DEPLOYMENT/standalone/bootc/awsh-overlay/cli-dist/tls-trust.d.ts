/**
 * Process-wide TLS trust decision for the shell.
 *
 * main.ts relaxes certificate verification (NODE_TLS_REJECT_UNAUTHORIZED=0) at
 * import time when EVERY configured endpoint is the private self-signed fleet.
 * But the endpoint is not final at import: when local Genesis is unreachable,
 * applyCloudFallback() repoints the shell at a PUBLIC CA-issued edge and the
 * user's bearer/PAT is then sent there. With the flag still set, that request is
 * MITM-exposed -- the exact hole the import-time gate was written to close.
 *
 * So the relaxation is tracked, and every endpoint change is reconciled: moving
 * to a public host restores strict verification. Node reads the env var on
 * every tls.connect (undici's fetch included), so deleting it takes effect for
 * the next connection -- and no connection to the public edge exists before the
 * failover. The relaxation is one-way: once strict, it never relaxes again in
 * this process. An operator's own NODE_TLS_REJECT_UNAUTHORIZED is never touched.
 */
/** True for loopback / RFC1918 / .local / .internal hosts. */
export declare function isPrivateHost(url: string, unparseableIsPrivate?: boolean): boolean;
type Env = Record<string, string | undefined>;
/** Relax verification for the private trust domain -- only if nobody set the flag. */
export declare function relaxTlsForPrivateTrustDomain(env?: Env): boolean;
/** Call on EVERY endpoint change. Restores strict TLS when the new endpoint is public. */
export declare function reconcileTlsForEndpoint(url: string, env?: Env): 'strict-restored' | 'unchanged';
export declare function tlsRelaxedByShell(): boolean;
/** Test seam only. */
export declare function _resetTlsTrustForTests(): void;
export {};
