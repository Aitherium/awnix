export type KGType = 'user' | 'tool' | 'memory' | 'agent' | 'entity' | 'source';
export interface KGNode {
    id: string;
    type: KGType;
    label: string;
    weight: number;
}
export interface KGEdge {
    from: string;
    to: string;
    rel?: string;
    weight?: number;
}
export interface KnowledgeGraph {
    nodes: Map<string, KGNode>;
    edges: KGEdge[];
}
export declare function emptyGraph(): KnowledgeGraph;
/** Accumulate graph structure from a single SSE event (client-side, no backend). */
export declare function accumulateGraph(g: KnowledgeGraph, eventType: string, data: any): void;
/** Merge a backend 'knowledge_graph' event ({nodes,edges}) into the graph. */
export declare function mergeGraphEvent(g: KnowledgeGraph, data: any): void;
/**
 * Render the graph as a clustered box-drawing tree rooted at the turn: the root,
 * then each node type as a branch with its nodes (heat-coloured by weight). A
 * true force-directed layout isn't legible in a terminal; this clustered tree is.
 */
export declare function buildKnowledgeGraph(g: KnowledgeGraph | null, width: number): string[];
