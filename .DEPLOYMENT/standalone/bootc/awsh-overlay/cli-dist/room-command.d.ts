/**
 * `aither room` — watch the AitherAeon room: six pillar lanes, every agent surface.
 *
 * Deliberately renders to plain stdout rather than taking over the blessed screen.
 * `aither room --follow` is the thing you leave open in a second terminal while you
 * work, and a full-screen TUI that repaints cannot be scrolled back through or piped
 * into a file. The pure view function (tui/room-view.ts) is shared, so when the room
 * becomes a pane inside the REPL it renders identically.
 */
export declare function runRoomCommand(args: string[]): Promise<number>;
