import type { PortraitCropMode } from './tui/portrait.js';
import { type ProtocolPreference } from './tui/terminal-graphics.js';
export interface AvatarCmdArgs {
    sub: 'show' | 'list' | 'use' | 'protocol' | 'crop' | 'demo' | 'sync' | 'help';
    target: string;
    emotion: string;
    protocol?: ProtocolPreference;
    cols: number;
    crop?: PortraitCropMode;
    animate: boolean;
}
export declare function parseAvatarArgs(argv: string[]): AvatarCmdArgs;
export interface AvatarCommandDeps {
    write?: (s: string) => void;
    env?: NodeJS.ProcessEnv;
    configPath?: string;
}
export declare function runAvatarCommand(argv: string[], deps?: AvatarCommandDeps): Promise<number>;
