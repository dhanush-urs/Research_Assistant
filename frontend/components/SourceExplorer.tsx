import { useState, useMemo } from "react";
import { ExternalLink, Database, SearchCode, FileText, Download, ShieldCheck, Bookmark, AlertCircle, CheckCircle } from "lucide-react";
import { motion } from "framer-motion";
import { Sheet, SheetContent, SheetTitle } from "./ui/sheet";
import { Badge } from "./ui/badge";
import { safeDomain, safeUrl } from "@/lib/api";

interface SourceExplorerProps {
  reportData: any;
  extractionStats: any;
}

interface NormalizedSource {
  id: string;
  url: string;
  title: string;
  domain: string;
  source_type: string;
  quality_score: number;
  quality_tier: string;
  status: "passed" | "rejected" | "pending" | "extracted";
  extraction_status: "success" | "failed" | "timeout" | "blocked" | "unknown";
  reject_reason?: string;
  freshness_label: string;
  credibility_score?: number;
  publication_date?: string;
  category?: string;
}

export default function SourceExplorer({ reportData, extractionStats }: SourceExplorerProps) {
  const [selectedDoc, setSelectedDoc] = useState<NormalizedSource | null>(null);
  const [showRejected, setShowRejected] = useState(false);

  // ============================================================
  // CANONICAL SOURCE RESOLUTION
  // Priority: evidence_graph (enriched) → fact_check (validated) → extraction (documents) → search (raw sources)
  // Deduplicate by URL, prefer enriched records
  // CRITICAL: fact_check MUST be checked before extraction to preserve sources when evidence_graph fails
  // ============================================================
  const canonicalSources = useMemo((): NormalizedSource[] => {
    const sourceMap = new Map<string, NormalizedSource>();

    // Priority 1: Evidence Graph (most enriched - has graph relationships, quality tiers)
    const evidenceSources = reportData?.evidence?.source_nodes || [];
    evidenceSources.forEach((s: any) => {
      if (!s?.url) return;
      const normalized: NormalizedSource = {
        id: s.id || s.url,
        url: s.url,
        title: s.title || safeDomain(s.url),
        domain: s.domain || safeDomain(s.url),
        source_type: s.source_type || "unknown",
        quality_score: s.quality_score || 0,
        quality_tier: s.quality_tier || "Tier 4",
        status: s.status || "pending",
        extraction_status: s.extraction_status || "unknown",
        reject_reason: s.reject_reason,
        freshness_label: s.freshness_label || "Unknown",
        credibility_score: s.credibility_score,
        publication_date: s.publication_date,
        category: s.category,
      };
      sourceMap.set(normalized.url, normalized);
    });

    // Priority 2: Fact Checker Output (fill gaps WITHOUT overwriting enriched evidence_graph fields)
    const factCheckDocs = reportData?.factCheck?.documents || [];
    factCheckDocs.forEach((d: any) => {
      const url = d?.url;
      if (!url) return;
      const existing = sourceMap.get(url);
      const normalized: NormalizedSource = {
        id: d.id || url,
        url: url,
        title: d.title || safeDomain(url),
        domain: d.domain || safeDomain(url),
        source_type: d.source_type || "unknown",
        quality_score: d.quality_score || 0,
        quality_tier: d.quality_tier || "Tier 4",
        status: d.status || "extracted",
        extraction_status: d.extraction_status || "unknown",
        reject_reason: d.reject_reason,
        freshness_label: d.freshness_label || "Unknown",
        credibility_score: d.credibility_score,
        publication_date: d.publication_date,
        category: d.category,
      };
      if (existing) {
        sourceMap.set(url, { ...normalized, ...existing });
      } else {
        sourceMap.set(url, normalized);
      }
    });

    // Priority 3: Extraction Documents (fill gaps only)
    const extractedDocs = reportData?.extraction?.documents || [];
    extractedDocs.forEach((d: any) => {
      const url = d?.url;
      if (!url) return;
      const existing = sourceMap.get(url);
      const normalized: NormalizedSource = {
        id: d.id || url,
        url: url,
        title: d.title || safeDomain(url),
        domain: d.domain || safeDomain(url),
        source_type: d.source_type || "unknown",
        quality_score: d.quality_score || 0,
        quality_tier: d.quality_tier || "Tier 4",
        status: d.status || "extracted",
        extraction_status: d.extraction_status || "unknown",
        reject_reason: d.reject_reason,
        freshness_label: d.freshness_label || "Unknown",
        credibility_score: d.credibility_score,
        publication_date: d.publication_date,
        category: d.category,
      };
      if (existing) {
        sourceMap.set(url, { ...normalized, ...existing });
      } else {
        sourceMap.set(url, normalized);
      }
    });

    // Priority 4: Search Sources (raw - minimal metadata)
    const searchSources = reportData?.sources?.sources || [];
    searchSources.forEach((s: any) => {
      const url = s?.url;
      if (url && !sourceMap.has(url)) {
        const normalized: NormalizedSource = {
          id: s.id || url,
          url: url,
          title: s.title || safeDomain(url),
          domain: s.domain || safeDomain(url),
          source_type: s.source_type || "unknown",
          quality_score: (s.credibility_score || 0) <= 1 ? Math.round((s.credibility_score || 0) * 100) : (s.credibility_score || 0),
          quality_tier: "Tier 4",
          status: "pending",
          extraction_status: "unknown",
          reject_reason: undefined,
          freshness_label: "Unknown",
          credibility_score: s.credibility_score,
          publication_date: s.publication_date,
          category: undefined,
        };
        sourceMap.set(url, normalized);
      }
    });

    // Convert to array and sort: passed first, then by quality score desc
    const sources = Array.from(sourceMap.values());
    sources.sort((a, b) => {
      // Passed sources first
      const aPassed = a.status === "passed" ? 1 : 0;
      const bPassed = b.status === "passed" ? 1 : 0;
      if (aPassed !== bPassed) return bPassed - aPassed;
      // Then by quality score
      return b.quality_score - a.quality_score;
    });

    return sources;
  }, [reportData]);

  // Split into verified and rejected
  const verifiedSources = canonicalSources.filter(s => s.status === "passed");
  const rejectedSources = canonicalSources.filter(s => s.status === "rejected");
  const pendingSources = canonicalSources.filter(s => s.status === "pending" || s.status === "extracted");
  const displaySources = showRejected ? canonicalSources : [...verifiedSources, ...pendingSources];

  // Compute claim counts from evidence graph edges
  const edges = reportData?.evidence?.edges || [];
  const idToUrl: Record<string, string> = {};
  (reportData?.evidence?.source_nodes || []).forEach((s: any) => idToUrl[s.id] = s.url);

  const claimCounts: Record<string, number> = {};
  const supportCounts: Record<string, number> = {};
  const contradictCounts: Record<string, number> = {};

  edges.forEach((edge: any) => {
    if (edge.relationship === "SUPPORTS" || edge.relationship === "CONTRADICTS") {
      const url = idToUrl[edge.source_id];
      if (url) {
        claimCounts[url] = (claimCounts[url] || 0) + 1;
        if (edge.relationship === "SUPPORTS") supportCounts[url] = (supportCounts[url] || 0) + 1;
        if (edge.relationship === "CONTRADICTS") contradictCounts[url] = (contradictCounts[url] || 0) + 1;
      }
    }
  });

  // Source type breakdown for verified sources only (case-insensitive normalization)
  const typeBreakdown = useMemo(() => {
    const typeCounts: Record<string, number> = {};
    verifiedSources.forEach((d: NormalizedSource) => {
      const raw = (d.source_type || "other").toLowerCase();
      let bucket = "other";
      if (raw.includes("academic") || raw.includes("journal") || raw.includes("peer")) bucket = "academic";
      else if (raw.includes("industry") || raw.includes("corporate")) bucket = "industry";
      else if (raw.includes("benchmark")) bucket = "benchmark";
      else if (raw.includes("news")) bucket = "news";
      else if (raw.includes("gov") || raw.includes("think tank")) bucket = "government";
      else if (raw.includes("standard")) bucket = "standards";
      typeCounts[bucket] = (typeCounts[bucket] || 0) + 1;
    });
    return [
      { type: "academic", color: "bg-blue-500", label: "Academic" },
      { type: "industry", color: "bg-purple-500", label: "Industry" },
      { type: "benchmark", color: "bg-green-500", label: "Benchmarks" },
      { type: "news", color: "bg-yellow-500", label: "News" },
      { type: "government", color: "bg-orange-500", label: "Gov / Policy" },
      { type: "standards", color: "bg-red-500", label: "Standards" },
      { type: "other", color: "bg-slate-500", label: "Other" },
    ]
      .map((item) => ({ ...item, count: typeCounts[item.type] || 0 }))
      .filter((item) => item.count > 0);
  }, [verifiedSources]);

  // Determine empty state
  const emptyState = useMemo(() => {
    if (!reportData) return { type: "NO_DATA", message: "No research data available." };
    if (canonicalSources.length === 0) return { type: "NO_SOURCES", message: "No sources found for this query." };
    if (verifiedSources.length === 0 && pendingSources.length === 0 && rejectedSources.length > 0) {
      return { type: "ALL_REJECTED", message: "All sources were rejected during fact-checking.", rejectedCount: rejectedSources.length };
    }
    return null;
  }, [canonicalSources, verifiedSources, pendingSources, rejectedSources, reportData]);

  const container = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.05 } }
  };

  const item = {
    hidden: { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0 }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case "passed": return <CheckCircle className="w-3 h-3 text-green-500" />;
      case "rejected": return <AlertCircle className="w-3 h-3 text-red-500" />;
      default: return <AlertCircle className="w-3 h-3 text-yellow-500" />;
    }
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      {/* Header */}
      <div className="flex justify-between items-center p-4 border-b border-white/5 bg-[#111113]">
        <div className="flex items-center space-x-2">
          <Database className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Source Directory</h3>
        </div>
        <div className="flex items-center space-x-2">
          <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/60">
            {verifiedSources.length} Verified
          </div>
          {rejectedSources.length > 0 && (
            <div className="px-2 py-0.5 rounded-md bg-red-500/10 border border-red-500/20 text-xs text-red-500">
              {rejectedSources.length} Rejected
            </div>
          )}
          {pendingSources.length > 0 && (
            <div className="px-2 py-0.5 rounded-md bg-yellow-500/10 border border-yellow-500/20 text-xs text-yellow-500">
              {pendingSources.length} Pending
            </div>
          )}
        </div>
      </div>

      {/* Diversity Breakdown (verified sources only) */}
      {verifiedSources.length > 0 && (
        <div className="px-6 pt-6 pb-2 max-w-7xl mx-auto w-full">
          <h4 className="text-[10px] uppercase font-semibold text-white/40 tracking-wider mb-2">Diversity Breakdown (Verified)</h4>
          <div className="flex w-full h-2 rounded-full overflow-hidden bg-white/5 mb-3 border border-white/5">
            {typeBreakdown.map((item, idx) => (
              <div key={idx} style={{ width: `${(item.count / verifiedSources.length) * 100}%` }} className={item.color} title={`${item.label}: ${item.count}`} />
            ))}
          </div>
          <div className="flex flex-wrap gap-4">
            {typeBreakdown.map((item, idx) => (
              <div key={idx} className="flex items-center text-xs font-medium text-white/60">
                <div className={`w-2.5 h-2.5 rounded-full mr-2 ${item.color} shadow-[0_0_8px_rgba(0,0,0,0.5)]`} />
                {item.label} <span className="opacity-50 ml-1">({item.count})</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Empty States */}
      {emptyState && (
        <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
          <Database className="w-12 h-12 mb-4 opacity-20" />
          <p className="text-center mb-2">{emptyState.message}</p>
          {emptyState.type === "ALL_REJECTED" && (
            <button 
              onClick={() => setShowRejected(true)}
              className="px-4 py-2 bg-red-600/10 text-red-500 border border-red-500/20 text-xs font-semibold rounded-lg hover:bg-red-600/20 transition-colors"
            >
              Show {emptyState.rejectedCount} Rejected Sources
            </button>
          )}
        </div>
      )}

      {/* Source Grid */}
      {displaySources.length > 0 && (
        <div className="flex-1 p-6 overflow-y-auto custom-scrollbar">
          <div className="flex justify-between items-center mb-4">
            <h4 className="text-[10px] uppercase font-semibold text-white/40 tracking-wider">
              {showRejected ? "All Sources" : "Verified & Pending Sources"}
            </h4>
            {rejectedSources.length > 0 && (
              <button
                onClick={() => setShowRejected(!showRejected)}
                className="px-3 py-1.5 text-xs font-medium rounded-lg border border-white/10 bg-white/5 hover:bg-white/10 transition-colors text-white/60 hover:text-white"
              >
                {showRejected ? "Hide Rejected" : `Show Rejected (${rejectedSources.length})`}
              </button>
            )}
          </div>

          <motion.div variants={container} initial="hidden" animate="show" className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 max-w-7xl mx-auto pb-12">
            {displaySources.map((doc: NormalizedSource, idx: number) => {
              const tier = doc.quality_tier || "Tier 4";
              const isTier1 = tier === "Tier 1";
              const claims = claimCounts[doc.url] || 0;
              const isRejected = doc.status === "rejected";
              const isVerified = doc.status === "passed";
              
              return (
                <motion.div 
                  variants={item} 
                  key={doc.url} 
                  onClick={() => setSelectedDoc(doc)}
                  className={`flex flex-col bg-[#18181B] border border-white/5 rounded-xl p-5 shadow-lg hover:border-white/20 transition-all group relative overflow-hidden cursor-pointer ${isRejected ? 'border-red-500/30 bg-red-500/5' : ''}`}
                >
                  <div className="absolute top-0 right-0 w-32 h-32 bg-white/5 rounded-full blur-3xl -mr-16 -mt-16 opacity-0 group-hover:opacity-100 transition-opacity" />
                  
                  <div className="flex justify-between items-start mb-3 z-10">
                    <div className="flex flex-col space-y-1 pr-4">
                      <div className="flex items-center space-x-2">
                        <Badge variant="outline" className={`w-fit text-[10px] uppercase font-semibold tracking-wider ${isTier1 ? 'text-yellow-500 border-yellow-500/30 bg-yellow-500/10' : 'text-white/40 border-white/10 bg-white/5'}`}>
                          {tier}
                        </Badge>
                        {doc.freshness_label && doc.freshness_label !== "Unknown" && (
                          <Badge variant="outline" className={`w-fit text-[10px] uppercase font-semibold tracking-wider ${['0-6 Months', '6-12 Months'].includes(doc.freshness_label) ? 'text-green-400 border-green-400/30 bg-green-400/10' : 'text-white/30 border-white/10 bg-white/5'}`}>
                            {doc.freshness_label}
                          </Badge>
                        )}
                        {isRejected && (
                          <Badge variant="outline" className="w-fit text-[10px] uppercase font-semibold tracking-wider text-red-500 border-red-500/30 bg-red-500/10">
                            Rejected
                          </Badge>
                        )}
                      </div>
                      <h4 className="font-medium text-sm leading-snug text-white/90 group-hover:text-red-600 transition-colors line-clamp-2 mt-2" title={typeof doc.title === 'string' ? doc.title : 'Source'}>
                        {typeof doc.title === 'object' ? <pre className="text-[10px]">{JSON.stringify(doc.title)}</pre> : (doc.title || safeDomain(doc.url))}
                      </h4>
                    </div>
                    <ExternalLink className="w-4 h-4 text-white/20 group-hover:text-white/60 shrink-0 mt-1 transition-colors" />
                  </div>
                  
                  <div className="text-xs text-white/40 mb-4 line-clamp-1 flex items-center space-x-1">
                    <Bookmark className="w-3 h-3" />
                    <span>{doc.domain}</span>
                    <span className="mx-1">•</span>
                    <span>{doc.source_type || "Unknown Type"}</span>
                    <span className="mx-1">•</span>
                    <span className={`capitalize ${isVerified ? 'text-green-500' : isRejected ? 'text-red-500' : 'text-yellow-500'}`}>
                      {isRejected ? `Rejected: ${doc.reject_reason || 'Failed'}` : doc.status === "extracted" ? "Extracted" : doc.status || doc.extraction_status || "Pending"}
                    </span>
                  </div>
                  
                  <div className="flex items-center space-x-3 text-xs text-white/40 mt-auto pt-4 border-t border-white/5 z-10">
                    <div className="flex items-center space-x-1.5 px-2 py-1 rounded-md bg-[#111113] border border-white/5 shadow-inner">
                      <ShieldCheck className="w-3 h-3 text-white/30" />
                      <span className={`font-medium ${doc.quality_score > 80 ? 'text-white/60' : 'text-red-600/80'}`}>
                        {Math.round(doc.quality_score)}/100
                      </span>
                    </div>
                    <span className="ml-auto flex items-center bg-white/5 px-2 py-1 rounded-md border border-white/5">
                      <SearchCode className="w-3 h-3 mr-1.5 text-white/30" />
                      {claims} claims
                    </span>
                  </div>
                </motion.div>
              )
            })}
          </motion.div>
        </div>
      )}

      {/* Detail Sheet */}
      <Sheet open={!!selectedDoc} onOpenChange={(open) => !open && setSelectedDoc(null)}>
        <SheetContent side="right" className="w-[500px] sm:max-w-[600px] bg-[#09090B] border-l border-white/10 p-0 flex flex-col">
          {selectedDoc && (
            <>
              <div className="p-6 border-b border-white/10 bg-[#111113]">
                <div className="flex items-center justify-between mb-4">
                  <Badge variant="outline" className={`w-fit text-[10px] uppercase font-semibold tracking-wider ${selectedDoc.quality_tier === 'Tier 1' ? 'text-yellow-500 border-yellow-500/30 bg-yellow-500/10' : 'text-white/40 border-white/10 bg-white/5'}`}>
                    {selectedDoc.quality_tier || "Tier 4"} • {selectedDoc.source_type}
                  </Badge>
                  {selectedDoc.status === "rejected" && (
                    <Badge variant="outline" className="w-fit text-[10px] uppercase font-semibold tracking-wider text-red-500 border-red-500/30 bg-red-500/10">
                      Rejected
                    </Badge>
                  )}
                </div>
                <SheetTitle className="text-xl leading-tight text-white/90 mb-4">
                  {typeof selectedDoc.title === 'object' ? <pre className="text-xs">{JSON.stringify(selectedDoc.title)}</pre> : selectedDoc.title}
                </SheetTitle>
                <div className="flex items-center space-x-4">
                  {safeUrl(selectedDoc.url) && (
                    <a 
                      href={safeUrl(selectedDoc.url)} 
                      target="_blank" 
                      rel="noopener noreferrer"
                      className="flex items-center px-4 py-2 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 transition-colors"
                    >
                      <ExternalLink className="w-3.5 h-3.5 mr-2" />
                      Read Original
                    </a>
                  )}
                  {safeUrl(selectedDoc.url) && selectedDoc.url.toLowerCase().endsWith(".pdf") && (
                    <a 
                      href={safeUrl(selectedDoc.url)} 
                      target="_blank" 
                      rel="noopener noreferrer"
                      className="flex items-center px-4 py-2 bg-red-600/10 text-red-500 border border-red-600/20 text-xs font-semibold rounded-lg hover:bg-red-600/20 transition-colors"
                    >
                      <Download className="w-3.5 h-3.5 mr-2" />
                      Download PDF
                    </a>
                  )}
                </div>
              </div>
              
              <div className="flex-1 overflow-y-auto p-6 space-y-8 custom-scrollbar">
                
                {/* Metadata Grid */}
                <div className="grid grid-cols-2 gap-4">
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Publisher Domain</span>
                    <span className="text-sm text-white/80 font-medium truncate">{selectedDoc.domain}</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Quality Score</span>
                    <span className="text-sm text-white/80 font-medium truncate">{Math.round(selectedDoc.quality_score || 0)}/100</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Pipeline Status</span>
                    <span className={`text-sm font-medium truncate capitalize ${selectedDoc.status === 'passed' ? 'text-green-500' : selectedDoc.status === 'rejected' ? 'text-red-500' : 'text-yellow-500'}`}>{selectedDoc.status || "pending"}</span>
                    {selectedDoc.status === 'rejected' && selectedDoc.reject_reason && (
                      <span className="text-xs text-red-500/80 mt-1">{selectedDoc.reject_reason}</span>
                    )}
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Recency</span>
                    <span className={`text-sm font-medium truncate ${['0-6 Months', '6-12 Months'].includes(selectedDoc.freshness_label) ? 'text-green-400' : 'text-white/80'}`}>{selectedDoc.freshness_label || "Unknown"}</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Supporting Claims</span>
                    <span className="text-sm text-green-500/80 font-medium truncate">{supportCounts[selectedDoc.url] || 0} extracted</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Contradicting Claims</span>
                    <span className="text-sm text-red-500/80 font-medium truncate">{contradictCounts[selectedDoc.url] || 0} extracted</span>
                  </div>
                </div>

                {/* Abstract / Summary */}
                <div className="space-y-3">
                  <h4 className="text-sm font-semibold flex items-center text-white/80">
                    <FileText className="w-4 h-4 mr-2 text-white/40" />
                    Document Context
                  </h4>
                  <div className="p-4 rounded-xl bg-[#111113] border border-white/10 text-sm leading-relaxed text-white/60">
                    <p className="break-all">{selectedDoc.url}</p>
                    {selectedDoc.publication_date && (
                      <p className="mt-2"><strong>Publication Date:</strong> {selectedDoc.publication_date}</p>
                    )}
                    {selectedDoc.credibility_score && (
                      <p className="mt-2"><strong>Credibility Score:</strong> {selectedDoc.credibility_score}/100</p>
                    )}
                    <p className="mt-4 italic opacity-50">This source contributed {claimCounts[selectedDoc.url] || 0} verified claims to the final synthesis.</p>
                  </div>
                </div>
                
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
