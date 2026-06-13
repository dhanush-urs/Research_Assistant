import { ScrollArea } from "./ui/scroll-area";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "./ui/accordion";
import { Lightbulb, ExternalLink, ShieldAlert, Sparkles, TrendingUp, AlertTriangle } from "lucide-react";
import { motion } from "framer-motion";

interface FindingsViewProps {
  reportData: any;
}

export default function FindingsView({ reportData }: FindingsViewProps) {
  const analysis = reportData?.analysis || {};
  const consensus = reportData?.consensus || {};
  
  const findings = consensus.consensus_findings || [];
  const disputed = consensus.disputed_findings || [];
  const emerging = consensus.emerging_findings || [];
  
  const highConfidence = analysis.high_confidence_conclusions || [];
  const researchGaps = analysis.research_gaps || [];
  const futurePredictions = analysis.future_predictions || [];

  if (!findings || findings.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <Lightbulb className="w-12 h-12 mb-4 opacity-20" />
        <p>Findings will appear here once the Analyst agent completes synthesis.</p>
      </div>
    );
  }

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.1 }
    }
  };

  const item = {
    hidden: { opacity: 0, scale: 0.98 },
    show: { opacity: 1, scale: 1 }
  };

  const renderFindingCard = (finding: any, idx: number, type: "consensus" | "disputed" | "emerging") => {
    const conf = finding.confidence_score || finding.confidence || 0;
    const confColor = conf > 80 ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.4)]" : 
                      conf > 60 ? "bg-white/40 shadow-[0_0_12px_rgba(255,255,255,0.1)]" : 
                      "bg-red-600 shadow-[0_0_12px_rgba(220,38,38,0.4)]";
                      
    const borderGlow = type === "disputed" ? "border-red-900/50 hover:border-red-500/50" : 
                       type === "emerging" ? "border-yellow-900/50 hover:border-yellow-500/50" : 
                       "border-white/10 hover:border-white/20";
    
    return (
      <motion.div variants={item} key={`${type}-${idx}`} className={`bg-[#18181B] border rounded-xl overflow-hidden shadow-2xl relative transition-all ${borderGlow}`}>
        {type === "disputed" && <div className="absolute top-0 right-0 w-32 h-32 bg-red-600/10 rounded-full blur-3xl -mr-16 -mt-16" />}
        {type === "emerging" && <div className="absolute top-0 right-0 w-32 h-32 bg-yellow-500/10 rounded-full blur-3xl -mr-16 -mt-16" />}
        
        <div className="p-6 relative z-10">
          <div className="flex items-center space-x-2 mb-3">
            {type === "disputed" && <ShieldAlert className="w-4 h-4 text-red-500" />}
            {type === "emerging" && <Sparkles className="w-4 h-4 text-yellow-500" />}
            {type === "consensus" && <Lightbulb className="w-4 h-4 text-white/40" />}
            <span className={`text-xs uppercase font-semibold tracking-wider ${type === "disputed" ? 'text-red-500' : type === "emerging" ? 'text-yellow-500' : 'text-white/40'}`}>
              {type === "disputed" ? "Contradiction Detected" : type === "emerging" ? "Emerging Trend" : "Consensus Finding"}
            </span>
          </div>
          
          <h4 className="font-medium text-base leading-relaxed text-white/90 mb-4">
            {finding.finding}
          </h4>
          
          {finding.confidence_explanation && (
            <p className="text-sm text-white/50 mb-6 italic border-l-2 border-white/10 pl-3">
              "{finding.confidence_explanation}"
            </p>
          )}
          
          <div className="flex items-center space-x-4">
            <div className="flex-1 flex flex-col space-y-2">
              <div className="flex justify-between items-center text-xs text-white/40 uppercase tracking-widest font-semibold">
                <span>Confidence</span>
                <span>{conf}%</span>
              </div>
              <div className="w-full h-1.5 bg-white/5 rounded-full overflow-hidden">
                <motion.div 
                  initial={{ width: 0 }}
                  animate={{ width: `${conf}%` }}
                  transition={{ duration: 1, ease: "easeOut", delay: 0.2 + (idx * 0.1) }}
                  className={`h-full rounded-full ${confColor}`} 
                />
              </div>
            </div>
            
            <div className="w-px h-8 bg-white/10 mx-2" />
            
            <div className="flex flex-col space-y-1">
              <span className="text-[10px] uppercase tracking-widest font-semibold text-white/40">Sources</span>
              <span className="text-sm font-medium text-white/80">{(finding.supporting_sources?.length || 0) + (finding.contradicting_sources?.length || 0)}</span>
            </div>
          </div>
        </div>
        
        {((finding.supporting_sources && finding.supporting_sources.length > 0) || 
          (finding.contradicting_sources && finding.contradicting_sources.length > 0)) && (
          <div className="px-6 border-t border-white/5 bg-white/[0.02]">
            <Accordion type="single" collapsible className="w-full">
              <AccordionItem value="evidence" className="border-none">
                <AccordionTrigger className="py-4 text-xs font-medium hover:no-underline text-white/50 hover:text-white/80 transition-colors uppercase tracking-wider">
                  Trace Evidence
                </AccordionTrigger>
                <AccordionContent>
                  <div className="space-y-4 pb-4">
                    {finding.supporting_sources && finding.supporting_sources.length > 0 && (
                      <div className="space-y-2">
                        <span className="text-xs font-semibold text-green-500/80 uppercase tracking-wider">Supports</span>
                        <ul className="space-y-2">
                          {finding.supporting_sources.map((source: string, sIdx: number) => (
                            <li key={`sup-${sIdx}`} className="flex items-start space-x-2 text-[12px]">
                              <ExternalLink className="w-3 h-3 text-white/30 mt-0.5 shrink-0" />
                              <a href={source} target="_blank" rel="noopener noreferrer" className="text-white/60 hover:text-white hover:underline break-all leading-tight">
                                {source}
                              </a>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    
                    {finding.contradicting_sources && finding.contradicting_sources.length > 0 && (
                      <div className="space-y-2 pt-2 border-t border-white/5">
                        <span className="text-xs font-semibold text-red-500/80 uppercase tracking-wider">Contradicts</span>
                        <ul className="space-y-2">
                          {finding.contradicting_sources.map((source: string, sIdx: number) => (
                            <li key={`con-${sIdx}`} className="flex items-start space-x-2 text-[12px]">
                              <ExternalLink className="w-3 h-3 text-white/30 mt-0.5 shrink-0" />
                              <a href={source} target="_blank" rel="noopener noreferrer" className="text-white/60 hover:text-white hover:underline break-all leading-tight">
                                {source}
                              </a>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                </AccordionContent>
              </AccordionItem>
            </Accordion>
          </div>
        )}
      </motion.div>
    );
  };

  const renderSimpleList = (items: string[], icon: any, title: string, colorClass: string) => {
    if (!items || items.length === 0) return null;
    return (
      <div className="space-y-4 mb-8">
        <h3 className={`text-sm font-semibold flex items-center uppercase tracking-widest ${colorClass}`}>
          {icon}
          {title}
        </h3>
        <div className="grid grid-cols-1 gap-3">
          {items.map((item, idx) => (
            <div key={idx} className="p-4 rounded-xl bg-[#18181B] border border-white/5 text-sm text-white/80 leading-relaxed shadow-sm">
              {item}
            </div>
          ))}
        </div>
      </div>
    );
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex items-center justify-between p-4 border-b border-white/5 bg-[#111113] flex-none">
        <div className="flex items-center space-x-2">
          <Lightbulb className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Deep Research Analysis</h3>
        </div>
        <div className="flex space-x-2">
          <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/60">
            {findings.length} Verified
          </div>
          <div className="px-2 py-0.5 rounded-md bg-red-500/10 border border-red-500/20 text-xs text-red-500">
            {disputed.length} Contradictions
          </div>
        </div>
      </div>
      
      <div className="flex-1 p-6 overflow-y-auto custom-scrollbar">
        <motion.div variants={container} initial="hidden" animate="show" className="max-w-4xl mx-auto pb-12 space-y-12">
          
          {/* Top Level Insights */}
          <div className="space-y-8">
            {renderSimpleList(highConfidence, <ShieldAlert className="w-4 h-4 mr-2" />, "High Confidence Conclusions", "text-white/80")}
            {renderSimpleList(researchGaps, <AlertTriangle className="w-4 h-4 mr-2" />, "Research Gaps & Blind Spots", "text-red-400")}
            {renderSimpleList(futurePredictions, <TrendingUp className="w-4 h-4 mr-2" />, "Future Trajectories", "text-blue-400")}
          </div>
          
          {/* Evidence Blocks */}
          <div className="space-y-6">
            <h3 className="text-sm font-semibold flex items-center uppercase tracking-widest text-white/40 mb-6">
              <Database className="w-4 h-4 mr-2" />
              Evidence Traceability
            </h3>
            
            {disputed.map((f: any, idx: number) => renderFindingCard(f, idx, "disputed"))}
            {emerging.map((f: any, idx: number) => renderFindingCard(f, idx, "emerging"))}
            {findings.map((f: any, idx: number) => renderFindingCard(f, idx, "consensus"))}
          </div>

        </motion.div>
      </div>
    </div>
  );
}
