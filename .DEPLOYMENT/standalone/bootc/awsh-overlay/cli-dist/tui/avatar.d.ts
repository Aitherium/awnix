export type AvatarStatus = 'idle' | 'thinking' | 'talking' | 'done' | 'error';
export interface Affect {
    valence?: number;
    arousal?: number;
    mood?: string;
    dominant_sensation?: string;
}
export interface AvatarState {
    status: AvatarStatus;
    affect?: Affect;
}
/** Derive an emotion key from affect: sensation first, else valence/arousal. */
export declare function emotionFromAffect(a: Affect | undefined): string;
/**
 * Render the 4-line face + a tag line. Fixed inner width → every line is the
 * same width, so columns never drift. `tick` drives blink + talking mouth.
 */
export declare function renderAvatar(state: AvatarState, tick: number): string[];
/** A single-line compact variant for tight spaces: (◕‿◕) mood */
export declare function renderAvatarInline(state: AvatarState, tick: number): string;
/** Map a chat/turn status + streaming flag to an avatar status. */
export declare function statusFromTurn(opts: {
    running: boolean;
    streaming: boolean;
    errored: boolean;
    everRan: boolean;
}): AvatarStatus;
/** All known emotion keys (for tests / a mood-cycling demo). */
export declare const EMOTIONS: string[];
