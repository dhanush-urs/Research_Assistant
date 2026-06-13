import { useState } from "react";
import { ExternalLink, Database, SearchCode, FileText, Download, ShieldCheck, Bookmark, Link as LinkIcon } from "lucide-react";
import { motion } from "framer-motion";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "./ui/sheet";
import { Badge } from "./ui/badge";

interface SourceExplorerProps {
  reportData: any;
  extractionStats: any;
}

export default function SourceExplorer({ reportData, extractionStats }: SourceExplorerProps) {
  const documents = reportData?.evidence?.source_nodes || [];
  const edges = reportData?.evidence?.edges || [];
  
  const [selectedDoc, setSelectedDoc] = useState<any>(null);

  const claimCounts: Record<string, number> = {};
  const supportCounts: Record<string, number> = {};
  const contradictCounts: Record<string, number> = {};

  edges.forEach((edge: any) => {
    if (edge.relationship === "SUPPORTS" || edge.relationship === "CONTRADICTS") {
      claimCounts[edge.source_id] = (claimCounts[edge.source_id] || 0) + 1;
      if (edge.relationship === "SUPPORTS") supportCounts[edge.source_id] = (supportCounts[edge.source_id] || 0) + 1;
      if (edge.relationship === "CONTRADICTS") contradictCounts[edge.source_id] = (contradictCounts[edge.source_id] || 0) + 1;
    }
  });
  
  if (!documents || documents.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <Database className="w-12 h-12 mb-4 opacity-20" />
        <p>Extracted sources will appear here.</p>
      </div>
    );
  }

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.05 }
    }
  };

  const item = {
    hidden: { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0 }
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex justify-between items-center p-4 border-b border-white/5 bg-[#111113]">
        <div className="flex items-center space-x-2">
          <Database className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Source Directory</h3>
        </div>
        <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/60">
          {documents.length} Valid Sources
        </div>
      </div>
      
      <div className="flex-1 p-6 overflow-y-auto custom-scrollbar">
        <motion.div variants={container} initial="hidden" animate="show" className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 max-w-7xl mx-auto pb-12">
          {documents.map((doc: any, idx: number) => {
            const tier = doc.quality_tier || "Tier 4";
            const isTier1 = tier === "Tier 1";
            const claims = claimCounts[doc.id] || 0;
            
            return (
              <motion.div 
                variants={item} 
                key={idx} 
                onClick={() => setSelectedDoc(doc)}
                className="flex flex-col bg-[#18181B] border border-white/5 rounded-xl p-5 shadow-lg hover:border-white/20 transition-all group relative overflow-hidden cursor-pointer"
              >
                <div className="absolute top-0 right-0 w-32 h-32 bg-white/5 rounded-full blur-3xl -mr-16 -mt-16 opacity-0 group-hover:opacity-100 transition-opacity" />
                
                <div className="flex justify-between items-start mb-3 z-10">
                  <div className="flex flex-col space-y-1 pr-4">
                    <Badge variant="outline" className={`w-fit text-[10px] uppercase font-semibold tracking-wider ${isTier1 ? 'text-yellow-500 border-yellow-500/30 bg-yellow-500/10' : 'text-white/40 border-white/10 bg-white/5'}`}>
                      {tier}
                    </Badge>
                    <h4 className="font-medium text-sm leading-snug text-white/90 group-hover:text-red-600 transition-colors line-clamp-2 mt-2" title={doc.title}>
                      {doc.title || new URL(doc.url).hostname}
                    </h4>
                  </div>
                  <ExternalLink className="w-4 h-4 text-white/20 group-hover:text-white/60 shrink-0 mt-1 transition-colors" />
                </div>
                
                <div className="text-xs text-white/40 mb-4 line-clamp-1 flex items-center space-x-1">
                  <Bookmark className="w-3 h-3" />
                  <span>{doc.domain}</span>
                  <span className="mx-1">•</span>
                  <span>{doc.source_type}</span>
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

      <Sheet open={!!selectedDoc} onOpenChange={(open) => !open && setSelectedDoc(null)}>
        <SheetContent side="right" className="w-[500px] sm:max-w-[600px] bg-[#09090B] border-l border-white/10 p-0 flex flex-col">
          {selectedDoc && (
            <>
              <div className="p-6 border-b border-white/10 bg-[#111113]">
                <Badge variant="outline" className={`w-fit text-[10px] uppercase font-semibold tracking-wider mb-4 ${selectedDoc.quality_tier === 'Tier 1' ? 'text-yellow-500 border-yellow-500/30 bg-yellow-500/10' : 'text-white/40 border-white/10 bg-white/5'}`}>
                  {selectedDoc.quality_tier || "Tier 4"} • {selectedDoc.source_type}
                </Badge>
                <SheetTitle className="text-xl leading-tight text-white/90 mb-4">{selectedDoc.title}</SheetTitle>
                <div className="flex items-center space-x-4">
                  <a 
                    href={selectedDoc.url} 
                    target="_blank" 
                    rel="noopener noreferrer"
                    className="flex items-center px-4 py-2 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 transition-colors"
                  >
                    <ExternalLink className="w-3.5 h-3.5 mr-2" />
                    Read Original
                  </a>
                  {selectedDoc.url.toLowerCase().endsWith(".pdf") && (
                    <a 
                      href={selectedDoc.url} 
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
                    <span className="text-sm text-white/80 font-medium truncate">{selectedDoc.quality_score}/100</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Supporting Claims</span>
                    <span className="text-sm text-green-500/80 font-medium truncate">{supportCounts[selectedDoc.id] || 0} extracted</span>
                  </div>
                  <div className="flex flex-col space-y-1 p-3 rounded-lg bg-[#18181B] border border-white/5">
                    <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Contradicting Claims</span>
                    <span className="text-sm text-red-500/80 font-medium truncate">{contradictCounts[selectedDoc.id] || 0} extracted</span>
                  </div>
                </div>

                {/* Abstract / Summary */}
                <div className="space-y-3">
                  <h4 className="text-sm font-semibold flex items-center text-white/80">
                    <FileText className="w-4 h-4 mr-2 text-white/40" />
                    Document Context
                  </h4>
                  <div className="p-4 rounded-xl bg-[#111113] border border-white/10 text-sm leading-relaxed text-white/60">
                    {/* Display URL if no abstract is available directly in SourceNode */}
                    <p className="break-all">{selectedDoc.url}</p>
                    <p className="mt-4 italic opacity-50">Note: Full abstract extraction requires Analyst context not available in the compressed graph node. This source contributed {claimCounts[selectedDoc.id] || 0} verified claims to the final synthesis.</p>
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
