/**
 * AitherCapability v1 — GENERATED FILE, DO NOT EDIT BY HAND.
 *
 * Source of truth: AitherOS/config/capability-manifest.yaml
 * Regenerate:      python AitherOS/dev/tools/gen_capability_protocol.py
 *
 * Editing this file is pointless: check_capability_protocol_parity.py (CP004)
 * re-runs the generator and fails the build if this file differs.
 */
export interface Capability {
    id: string;
    display_name: string;
    kind: string;
    tools: string[];
    owning_agent: string;
    available: boolean;
    description: string;
    tier: string;
    requires_auth: boolean;
    icon: string;
    tags: string[];
    why_unavailable: string;
}
export declare const CAPABILITIES: Capability[];
export declare function findCapability(id: string): Capability | undefined;
export declare function capabilitiesByAgent(agent: string): Capability[];
