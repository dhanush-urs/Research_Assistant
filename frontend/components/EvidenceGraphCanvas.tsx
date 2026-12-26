import { useMemo, useRef, useState } from "react";
import { Network, ZoomIn, ZoomOut, RotateCcw, ExternalLink, Search, X } from "lucide-react";
import { safeDomain, safeUrl } from "@/lib/api";
import { Badge } from "./ui/badge";

interface EvidenceGraphCanvasProps {
  reportData: any;
}

type NodeKind = "source" | "claim" | "topic";

interface GraphNodeItem {
  id: string;
  kind: NodeKind;
  label: string;
  fullText: string;
  x: number;
  y: number;
  raw: any;
}

interface GraphEdgeItem {
  id: string;
  source: string;
  target: string;
  relationship: string;
}

const NODE_COLORS: Record<NodeKind, { fill: string; stroke: string; text: string }> = {
  source: { fill: "#172554", stroke: "#3b82f6", text: "#93c5fd" },
  claim: { fill: "#18181b", stroke: "#a1a1aa", text: "#e4e4e7" },
  topic: { fill: "#3b0764", stroke: "#a855f7", text: "#d8b4fe" },
};

const EDGE_COLORS: Record<string, string> = {
  SUPPORTS: "#22c55e",
  CONTRADICTS: "#ef4444",
  BELONGS_TO: "#a855f7",
};

export default function EvidenceGraphCanvas({ reportData }: EvidenceGraphCanvasProps) {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const dragStart = useRef<{ x: number; y: number; px: number; py: number } | null>(null);

  const [showSources, setShowSources] = useState(true);
  const [showClaims, setShowClaims] = useState(true);
  const [showTopics, setShowTopics] = useState(true);
  const [relFilter, setRelFilter] = useState<"ALL" | "SUPPORTS" | "CONTRADICTS" | "BELONGS_TO">("ALL");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  const { allNodes, allEdges, nodeMap } = useMemo(() => {
    const graph = reportData?.evidence || {};
    const srcRaw: any[] = graph.source_nodes || [];
    const claimRaw: any[] = graph.claim_nodes || [];
    const topicRaw: any[] = graph.topic_nodes || [];
    const edgeRaw: any[] = graph.edges || [];

    const acceptedFirst = [...srcRaw].sort((a, b) => (a.status === "passed" ? 0 : 1) - (b.status === "passed" ? 0 : 1));
    const colGap = 360;
    const nodes: GraphNodeItem[] = [];

    const srcSpacing = Math.max(46, Math.min(72, 1400 / Math.max(acceptedFirst.length, 1)));
    acceptedFirst.forEach((s, i) => {
      nodes.push({
        id: s.id,
        kind: "source",
        label: (s.title || safeDomain(s.url) || "Source").slice(0, 34),
        fullText: s.title || s.url || "Source",
        x: 130,
        y: 60 + i * srcSpacing,
        raw: s,
      });
    });

    const claimSpacing = Math.max(36, Math.min(60, 1400 / Math.max(claimRaw.length, 1)));
    claimRaw.forEach((c, i) => {
      nodes.push({
        id: c.id,
        kind: "claim",
        label: (c.text || "Claim").slice(0, 38),
        fullText: c.text || "Claim",
        x: 130 + colGap,
        y: 60 + i * claimSpacing,
        raw: c,
      });
    });

    const topicSpacing = Math.max(66, Math.min(110, 1400 / Math.max(topicRaw.length, 1)));
    topicRaw.forEach((t, i) => {
      nodes.push({
        id: t.id,
        kind: "topic",
        label: (t.semantic_name || t.name || "Topic").slice(0, 32),
        fullText: t.semantic_name || t.name || "Topic",
        x: 130 + colGap * 2,
        y: 80 + i * topicSpacing,
        raw: t,
      });
    });

    const nmap = new Map<string, GraphNodeItem>();
    nodes.forEach((n) => nmap.set(n.id, n));

    const edges: GraphEdgeItem[] = [];
    edgeRaw.forEach((e, i) => {
      if (e?.source_id && e?.target_id && nmap.has(e.source_id) && nmap.has(e.target_id)) {
        edges.push({
          id: `${e.source_id}-${e.target_id}-${e.relationship || "REL"}-${i}`,
          source: e.source_id,
          target: e.target_id,
          relationship: e.relationship || "RELATES_TO",
        });
      }
    });

    return { allNodes: nodes, allEdges: edges, nodeMap: nmap };
  }, [reportData]);

  const { visibleNodes, visibleEdges, highlightedIds } = useMemo(() => {
    const q = search.trim().toLowerCase();
    const kindAllowed = (k: NodeKind) =>
      (k === "source" && showSources) || (k === "claim" && showClaims) || (k === "topic" && showTopics);

    const vNodes = allNodes.filter((n) => {
      if (!kindAllowed(n.kind)) return false;
      if (!q) return true;
      return (
        n.fullText.toLowerCase().includes(q) ||
        (n.raw?.domain || "").toLowerCase().includes(q) ||
        (n.raw?.verification_status || "").toLowerCase().includes(q)
      );
    });
    const vSet = new Set(vNodes.map((n) => n.id));
    const vEdges = allEdges.filter((e) => {
      if (relFilter !== "ALL" && e.relationship !== relFilter) return false;
      return vSet.has(e.source) && vSet.has(e.target);
    });

    const focus = hoveredId || selectedId;
    const hSet = new Set<string>();
    if (focus) {
      hSet.add(focus);
      vEdges.forEach((e) => {
        if (e.source === focus) hSet.add(e.target);
        if (e.target === focus) hSet.add(e.source);
      });
    }
    return { visibleNodes: vNodes, visibleEdges: vEdges, highlightedIds: hSet };
  }, [allNodes, allEdges, showSources, showClaims, showTopics, relFilter, search, hoveredId, selectedId]);

  const selectedNode = selectedId ? nodeMap.get(selectedId) || null : null;

  const connectedEdges = useMemo(() => {
    if (!selectedNode) return [];
    return allEdges.filter((e) => e.source === selectedNode.id || e.target === selectedNode.id);
  }, [selectedNode, allEdges]);

  const canvasHeight = useMemo(() => {
    const maxY = allNodes.reduce((m, n) => Math.max(m, n.y), 400);
    return Math.max(520, maxY + 100);
  }, [allNodes]);

  if (!reportData?.evidence || allNodes.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/30 bg-[#09090B]">
        <Network className="w-10 h-10 mb-3 opacity-30" />
        <p className="text-sm text-center max-w-md">
          No evidence graph nodes available yet. Complete a research run or reopen a saved session to explore source-to-claim traceability.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 px-4 border-b border-white/5 bg-[#111113] flex-none">
        <div className="flex items-center space-x-2">
          <Network className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Evidence Graph</h3>
          <span className="text-[11px] text-white/40 font-mono">
            {visibleNodes.length}/{allNodes.length} nodes · {visibleEdges.length} edges
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative">
            <Search className="w-3 h-3 text-white/30 absolute left-2 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter nodes..."
              className="bg-[#18181B] border border-white/10 rounded-md pl-7 pr-2 py-1 text-xs text-white placeholder-white/30 focus:outline-none focus:border-white/25 w-36"
            />
          </div>

          <button
            onClick={() => setShowSources((v) => !v)}
            className={`px-2 py-1 rounded border text-[11px] transition-colors ${showSources ? "bg-blue-500/15 border-blue-500/40 text-blue-300" : "bg-white/5 border-white/10 text-white/40"}`}
          >
            Sources
          </button>
          <button
            onClick={() => setShowClaims((v) => !v)}
            className={`px-2 py-1 rounded border text-[11px] transition-colors ${showClaims ? "bg-zinc-500/20 border-zinc-400/40 text-zinc-200" : "bg-white/5 border-white/10 text-white/40"}`}
          >
            Claims
          </button>
          <button
            onClick={() => setShowTopics((v) => !v)}
            className={`px-2 py-1 rounded border text-[11px] transition-colors ${showTopics ? "bg-purple-500/15 border-purple-500/40 text-purple-300" : "bg-white/5 border-white/10 text-white/40"}`}
          >
            Topics
          </button>

          <select
            value={relFilter}
            onChange={(e) => setRelFilter(e.target.value as typeof relFilter)}
            aria-label="Filter edge relationship"
            className="bg-[#18181B] border border-white/10 rounded-md px-2 py-1 text-[11px] text-white/80 focus:outline-none"
          >
            <option value="ALL">All Edges</option>
            <option value="SUPPORTS">SUPPORTS</option>
            <option value="CONTRADICTS">CONTRADICTS</option>
            <option value="BELONGS_TO">BELONGS_TO</option>
          </select>

          <div className="flex items-center border border-white/10 rounded-md overflow-hidden bg-[#18181B]">
            <button onClick={() => setZoom((z) => Math.max(0.35, Number((z - 0.15).toFixed(2))))} className="p-1.5 hover:bg-white/10 text-white/70" aria-label="Zoom out">
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <span className="px-1.5 text-[10px] font-mono text-white/50">{Math.round(zoom * 100)}%</span>
            <button onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))} className="p-1.5 hover:bg-white/10 text-white/70" aria-label="Zoom in">
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            <button onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }} className="p-1.5 hover:bg-white/10 text-white/70 border-l border-white/10" aria-label="Reset zoom">
              <RotateCcw className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Main Split: SVG Canvas + Inspector */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        <div
          className={`flex-1 overflow-hidden relative bg-[#09090B] ${isDragging ? "cursor-grabbing" : "cursor-grab"}`}
          onMouseDown={(e) => {
            if ((e.target as HTMLElement).closest("[data-graph-node='true']")) return;
            setIsDragging(true);
            dragStart.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y };
          }}
          onMouseMove={(e) => {
            if (!isDragging || !dragStart.current) return;
            setPan({
              x: dragStart.current.px + (e.clientX - dragStart.current.x),
              y: dragStart.current.py + (e.clientY - dragStart.current.y),
            });
          }}
          onMouseUp={() => {
            setIsDragging(false);
            dragStart.current = null;
          }}
          onMouseLeave={() => {
            setIsDragging(false);
            dragStart.current = null;
          }}
          onWheel={(e) => {
            if (e.ctrlKey || e.metaKey) {
              e.preventDefault();
              setZoom((z) => Math.max(0.35, Math.min(2.2, Number((z - e.deltaY * 0.001).toFixed(2)))));
            }
          }}
        >
          <svg
            width="100%"
            height="100%"
            viewBox={`0 0 1050 ${Math.min(canvasHeight, 1600)}`}
            className="select-none"
            data-testid="evidence-graph-svg"
          >
            <g transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}>
              {/* Column Labels */}
              <text x="130" y="28" textAnchor="middle" fill="#71717a" fontSize="11" fontWeight="600">SOURCES</text>
              <text x="490" y="28" textAnchor="middle" fill="#71717a" fontSize="11" fontWeight="600">CLAIMS</text>
              <text x="850" y="28" textAnchor="middle" fill="#71717a" fontSize="11" fontWeight="600">TOPICS</text>

              {/* Edges */}
              {visibleEdges.map((edge) => {
                const s = nodeMap.get(edge.source);
                const t = nodeMap.get(edge.target);
                if (!s || !t) return null;
                const focus = hoveredId || selectedId;
                const active = !focus || edge.source === focus || edge.target === focus;
                const color = EDGE_COLORS[edge.relationship] || "#52525b";
                const sx = s.x + 95;
                const tx = t.x - 95;
                const mx = (sx + tx) / 2;
                return (
                  <path
                    key={edge.id}
                    d={`M ${sx} ${s.y} C ${mx} ${s.y}, ${mx} ${t.y}, ${tx} ${t.y}`}
                    fill="none"
                    stroke={color}
                    strokeWidth={active && focus ? 2 : 1}
                    strokeOpacity={active ? (focus ? 0.85 : 0.25) : 0.05}
                  />
                );
              })}

              {/* Nodes */}
              {visibleNodes.map((n) => {
                const colors = NODE_COLORS[n.kind];
                const focus = hoveredId || selectedId;
                const isSelected = selectedId === n.id;
                const isDimmed = focus ? !highlightedIds.has(n.id) : false;
                const rejected = n.kind === "source" && n.raw?.status === "rejected";
                return (
                  <g
                    key={n.id}
                    data-graph-node="true"
                    transform={`translate(${n.x - 95}, ${n.y - 14})`}
                    onClick={() => setSelectedId(n.id)}
                    onMouseEnter={() => setHoveredId(n.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    style={{ cursor: "pointer", opacity: isDimmed ? 0.2 : 1 }}
                  >
                    <rect
                      width="190"
                      height="28"
                      rx="6"
                      fill={rejected ? "#450a0a" : colors.fill}
                      stroke={isSelected ? "#ffffff" : rejected ? "#dc2626" : colors.stroke}
                      strokeWidth={isSelected ? 2 : 1}
                    />
                    <text x="8" y="18" fill={rejected ? "#fca5a5" : colors.text} fontSize="10">
                      {n.label}
                    </text>
                  </g>
                );
              })}
            </g>
          </svg>

          {/* Legend */}
          <div className="absolute bottom-3 left-3 flex items-center gap-3 px-3 py-1.5 rounded-lg bg-[#111113]/90 border border-white/10 text-[10px] text-white/60">
            <span className="flex items-center"><span className="w-2.5 h-0.5 bg-green-500 mr-1.5" /> Supports</span>
            <span className="flex items-center"><span className="w-2.5 h-0.5 bg-red-500 mr-1.5" /> Contradicts</span>
            <span className="flex items-center"><span className="w-2.5 h-0.5 bg-purple-500 mr-1.5" /> Belongs To</span>
          </div>
        </div>

        {/* Node Inspector Sidebar */}
        {selectedNode && (
          <aside className="w-[320px] flex-none border-l border-white/10 bg-[#111113] p-4 overflow-y-auto custom-scrollbar space-y-4">
            <div className="flex items-center justify-between">
              <Badge variant="outline" className="text-[10px] uppercase tracking-wider text-white/70 border-white/15">
                {selectedNode.kind}
              </Badge>
              <button onClick={() => setSelectedId(null)} className="text-white/40 hover:text-white" aria-label="Close inspector">
                <X className="w-4 h-4" />
              </button>
            </div>

            <p className="text-sm text-white/90 font-medium leading-snug">{selectedNode.fullText}</p>

            {selectedNode.kind === "source" && (
              <div className="space-y-2 text-xs text-white/60">
                <div><span className="text-white/40">Domain:</span> {selectedNode.raw?.domain}</div>
                <div><span className="text-white/40">Status:</span> <span className={selectedNode.raw?.status === "passed" ? "text-green-400" : "text-red-400"}>{selectedNode.raw?.status}</span></div>
                <div><span className="text-white/40">Quality:</span> {Math.round(selectedNode.raw?.quality_score || 0)}/100 ({selectedNode.raw?.quality_tier})</div>
                {selectedNode.raw?.publication_year && <div><span className="text-white/40">Year:</span> {selectedNode.raw.publication_year}</div>}
                {selectedNode.raw?.doi && <div className="break-all"><span className="text-white/40">DOI:</span> {selectedNode.raw.doi}</div>}
                {safeUrl(selectedNode.raw?.url) && (
                  <a href={safeUrl(selectedNode.raw.url)} target="_blank" rel="noopener noreferrer" className="inline-flex items-center text-red-400 hover:text-red-300 mt-1">
                    Open Source <ExternalLink className="w-3 h-3 ml-1" />
                  </a>
                )}
              </div>
            )}

            {selectedNode.kind === "claim" && (
              <div className="space-y-2 text-xs text-white/60">
                <div><span className="text-white/40">Verification:</span> <span className="text-white/90 capitalize">{selectedNode.raw?.verification_status || "unverified"}</span></div>
                <div><span className="text-white/40">Confidence:</span> {Math.round(selectedNode.raw?.confidence || 0)}%</div>
              </div>
            )}

            <div className="pt-3 border-t border-white/10 space-y-2">
              <h4 className="text-[10px] font-semibold uppercase tracking-widest text-white/40">
                Connected Trace ({connectedEdges.length})
              </h4>
              <div className="space-y-1.5">
                {connectedEdges.map((edge) => {
                  const otherId = edge.source === selectedNode.id ? edge.target : edge.source;
                  const other = nodeMap.get(otherId);
                  if (!other) return null;
                  return (
                    <button
                      key={edge.id}
                      onClick={() => setSelectedId(other.id)}
                      className="w-full text-left p-2 rounded bg-[#18181B] border border-white/5 hover:border-white/20 text-[11px] space-y-0.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="uppercase text-[9px] font-semibold" style={{ color: EDGE_COLORS[edge.relationship] || "#a1a1aa" }}>
                          {edge.relationship}
                        </span>
                        <span className="text-[9px] text-white/30 uppercase">{other.kind}</span>
                      </div>
                      <div className="text-white/75 line-clamp-2">{other.fullText}</div>
                    </button>
                  );
                })}
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
