/**
 * Neuron activity tracker and renderer for the TUI overlay (Ctrl+N).
 *
 * Tracks SSE events: neuron_fire, neurons_start, neurons_done.
 * Accumulates per-source statistics and renders a compact flame-graph panel
 * showing throughput history + per-source token distribution.
 *
 * Pure render functions (data → string[]) with single-cell glyphs only.
 */
/**
 * Per-source neuron activity snapshot.
 */
export interface NeuronSource {
    name: string;
    count: number;
    tokens: number;
}
/**
 * Accumulated neuron state across a turn or session.
 */
export interface NeuronState {
    totalFired: number;
    totalTokens: number;
    sources: NeuronSource[];
    history: number[];
}
/**
 * Create an empty neuron state.
 */
export declare function emptyNeuronState(): NeuronState;
/**
 * Accumulate a neuron event into the state.
 *
 * - neuron_fire: increment totalFired, aggregate per-source (by source name),
 *   push total_tokens to history.
 * - neurons_start: reset (optional, mostly for bookkeeping).
 * - neurons_done: optionally override totalFired and totalTokens from the event.
 */
export declare function accumulateNeuron(state: NeuronState, eventType: string, data: Record<string, any>): void;
/**
 * Pure render function: build the neuron activity panel.
 *
 * Returns an array of lines suitable for display in a blessed box widget.
 * Output is width-bounded and uses single-cell glyphs only.
 *
 * Layout:
 * - Header line: "Neurons - <totalFired> fired · <totalTokens> tok"
 * - Token history sparkline (braille, width-aware)
 * - Per-source flame bars, sorted by tokens descending
 * - Graceful "no neuron activity" message if empty
 */
export declare function buildNeuronPanel(state: NeuronState, width: number): string[];
