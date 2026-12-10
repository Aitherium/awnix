/**
 * `aither caps …` — what an agent may do ON YOUR BEHALF.
 *
 * A THIN client of the platform's effective-capability resolver. The answer is
 * computed once, on the platform, by joining the per-agent capability tokens
 * with the authenticated caller's RBAC role. adk, awnode and this shell all
 * read that one answer instead of each deriving their own.
 *
 * Two hand-maintained answers to "what may this agent do" drift, and the failure
 * is asymmetric: a surface that OVER-states reach invites you to authorise
 * something the fleet then refuses, while one that under-states it looks like a
 * broken feature. Neither is visible from the surface itself.
 *
 * UNLIKE `decisions`, THIS DOES NEED THE BACKEND. The decision store is a host
 * process that survives when Genesis does not; the capability resolver is not —
 * it needs the CapabilityEngine and the RBAC store, which live in the fleet. So
 * this reports "backend unreachable" rather than pretending to a local answer.
 *
 * THERE IS NO --principal FLAG, DELIBERATELY. The platform takes the principal
 * from the verified session behind the request. A flag would key an authz view
 * on caller-supplied input, which is how a second ceiling becomes a way to claim
 * someone else's.
 */
export declare function runCapsCommand(args: string[], baseUrl: string, headers?: Record<string, string>): Promise<number>;
