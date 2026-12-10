/**
 * avatar-autodock.ts — the portrait pane is ON by default.
 *
 * Measured 2026-11-16 (owner: "no avatar in awsh??"): the truecolor portrait pane and
 * its 12 emotion clips + talk frames shipped in assets/, but the pane only docked on
 * `/avatar` or Ctrl+P, so every launch showed the glyph placeholder face ("here",
 * "answering"). These pure helpers decide, at boot, whether to dock it and WHICH
 * character: the persona the owner set in awdesk's cast.json (aither -> aither-v2), so
 * the shell and the desk show the same face.
 *
 * Rendering supports native Kitty / iTerm2 / Sixel pixel graphics with automatic
 * area-averaged 24-bit truecolor half-block fallback (terminal-graphics.ts + portrait.ts).
 */
import type { PortraitCropMode } from './portrait.js';
import type { ProtocolPreference } from './terminal-graphics.js';
/** Dock at boot? Off with AWSH_AVATAR=0, on with AWSH_AVATAR=1, else ONLY on terminals
 *  with native pixel graphics (Kitty / Ghostty / WezTerm / iTerm2) and >= 90 cols.
 *  Half-block terminals (Windows Terminal, VS Code, plain truecolor) stay single-column
 *  by default; press Ctrl+P or run /avatar to toggle anytime. Pure. */
export declare function shouldAutoDock(env: NodeJS.ProcessEnv, columns: number): boolean;
/** Extract a persisted protocol preference from ~/.aither/config.json (pure). */
export declare function avatarProtocolFromConfig(cfg: Record<string, unknown> | null | undefined): ProtocolPreference;
/** Extract a persisted framing crop mode from ~/.aither/config.json (pure). */
export declare function avatarCropFromConfig(cfg: Record<string, unknown> | null | undefined): PortraitCropMode;
/** The cast.json path awdesk writes (Roaming\Desk on Windows, ~/.config/Desk elsewhere). */
export declare function castPath(env?: NodeJS.ProcessEnv, home?: string): string;
/** The portrait set matching the desk persona for `agent`, or null. Matches the cast
 *  character id ("aither-90044575", "aither-v2") against the available portrait names by
 *  longest prefix, so a VRM id maps onto its 2D portrait set. Pure. */
export declare function castPersonaAvatar(cast: unknown, agent: string, available: readonly string[]): string | null;
/** Read cast.json and resolve; null on any failure. */
export declare function personaAvatarFromCast(agent: string, available: readonly string[], file?: string): string | null;
/** Which clip plays for a turn phase: thinking (no tokens yet / tool running) plays the
 *  curious clip, so the pane says "working" without a word; otherwise the affect emotion. Pure. */
export declare function phaseEmotion(phase: 'idle' | 'thinking' | 'talking', affectEmotion: string): string;
