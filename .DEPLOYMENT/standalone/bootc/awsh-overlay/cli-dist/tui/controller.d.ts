import { type StreamRenderer } from '../renderer.js';
import type { TuiSurface } from './screen.js';
import { type Affect } from './avatar.js';
/** Optional hooks the REPL supplies to enrich the live render (affect → avatar). */
export interface TuiRendererOpts {
    getAffect?: () => Affect | null;
    /** When true, DON'T write the answer body to OUTPUT — the REPL reveals it in
     *  sync with AitherVoice audio instead (still tracks content for getContent). */
    suppressAnswerBody?: boolean;
    /** Voice mode: is audio ACTUALLY playing right now? Gates the talking mouth
     *  so it never flaps during silent token generation. */
    isSpeaking?: () => boolean;
}
export declare function createTuiRenderer(surface: TuiSurface, sessionId?: string, prompt?: string, rendererOpts?: TuiRendererOpts): StreamRenderer;
