import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "./ui/accordion";
import { Lightbulb, ExternalLink, ShieldAlert, Sparkles, TrendingUp, AlertTriangle, Database, WifiOff, FileQuestion, Zap, AlertCircle } from "lucide-react";
import { motion } from "framer-motion";
import { safeDomain, safeUrl } from "@/lib/api";

interface FindingsViewProps {
  reportData: any;
}

export default function FindingsView({ reportData }: FindingsViewProps) {
  const analysis = reportData?.analysis || {};
  const consensus = reportData?.consensus || {};
  const health = reportData?.health || {};
  const claims = reportData?.claims || {};
  
  // Backend stores confidence as 0-100 float
  const MIN_FINDING_CONFIDENCE = 40; // 40%
  const MIN_FINDING_SOURCES = 1;

  const normalizeConfidence = (confRaw: number): number => {
    const n = Number(confRaw);
    if (!Number.isFinite(n)) return 0;
    return Math.max(0, Math.min(100, n));
  };

  const validateFinding = (finding: any) => {
    if (!finding) return false;
    if (typeof finding === 'string') return true;

    const confRaw = finding.confidence_score !== undefined ? finding.confidence_score : (finding.confidence !== undefined ? finding.confidence : 0);
    const normalizedConf = normalizeConfidence(confRaw);
    if (normalizedConf < MIN_FINDING_CONFIDENCE) return false;

    const sourcesCount = (finding.supporting_sources?.length || 0) + (finding.contradicting_sources?.length || 0);
    if (sourcesCount < MIN_FINDING_SOURCES) return false;

    return true;
  };

  const rawFindings = (analysis?.consensus_findings && analysis.consensus_findings.length > 0) ? analysis.consensus_findings : (consensus?.consensus_findings || []);
  const rawDisputed = (analysis?.conflicting_findings && analysis.conflicting_findings.length > 0) ? analysis.conflicting_findings : (consensus?.disputed_findings || []);
  const rawEmerging = (consensus?.emerging_findings && consensus.emerging_findings.length > 0) ? consensus.emerging_findings : (analysis?.emerging_trends || []);

  const findings = rawFindings.filter(validateFinding);
  const disputed = rawDisputed.filter(validateFinding);
  const emerging = rawEmerging.filter(validateFinding);
  
  const highConfidence = analysis?.high_confidence_conclusions || [];
  const researchGaps = analysis?.research_gaps || [];
  const futurePredictions = analysis?.future_predictions || [];

  // Count verified claims for display (separate from findings)
  const verifiedClaimsCount = claims?.verified_claims?.length || 0;

  // Determine empty state reason
  const getEmptyState = () => {
    if (!reportData) return { type: "FRONTEND_DATA_MISSING", message: "No research data available." };
    
    const hasWriterFailure = health?.failed?.includes('writer');
    const hasProviderFailure = health?.failed?.some((f: string) => ['claim_extractor', 'claim_verifier', 'evidence_graph', 'analyst'].includes(f));
    const hasDegradedGeneration = health?.warnings?.some((w: string) => w.includes('degraded')) || analysis?.is_partial;
    const hasZeroCanonicalFindings = rawFindings.length === 0 && rawDisputed.length === 0 && rawEmerging.length === 0;
    const hasZeroAfterValidation = findings.length === 0 && disputed.length === 0 && emerging.length === 0;
    
    if (hasWriterFailure) return { type: "WRITER_FAILURE", message: "Writer generation failed. Canonical findings preserved but narrative generation unavailable." };
    if (hasProviderFailure) return { type: "PROVIDER_FAILURE", message: "Provider failure during analysis. Findings may be incomplete." };
    if (hasDegradedGeneration) return { type: "DEGRADED_GENERATION", message: "Analysis partially degraded due to provider limits. Displaying available findings." };
    if (hasZeroCanonicalFindings) return { type: "NO_FINDINGS", message: "No findings identified in the research." };
    if (hasZeroAfterValidation) return { type: "INSUFFICIENT_EVIDENCE", message: "Findings available but did not meet confidence/source thresholds." };
    
    return null;
  };

  const emptyState = getEmptyState();

  if (emptyState && (!findings || findings.length === 0) && (!disputed || disputed.length === 0) && (!emerging || emerging.length === 0)) {
    const icons: Record<string, any> = {
      WRITER_FAILURE: FileQuestion,
      PROVIDER_FAILURE: WifiOff,
      DEGRADED_GENERATION: Zap,
      NO_FINDINGS: Lightbulb,
      INSUFFICIENT_EVIDENCE: AlertCircle,
      FRONTEND_DATA_MISSING: FileQuestion,
    };
    const Icon = icons[emptyState.type] || Lightbulb;
    
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <Icon className="w-12 h-12 mb-4 opacity-20" />
        <p className="text-center max-w-md">{emptyState.message}</p>
        {emptyState.type === "WRITER_FAILURE" && (
          <p className="text-xs text-white/40 mt-2">Verified claims and evidence are preserved in Sources and Evidence tabs.</p>
        )}
        {/* Show verified claims count separately when findings are unavailable */}
        {verifiedClaimsCount > 0 && emptyState.type !== "NO_FINDINGS" && (
          <div className="mt-4 p-4 bg-blue-900/20 border border-blue-500/20 rounded-lg text-sm text-blue-400">
            <strong>{verifiedClaimsCount} verified claims</strong> available in Evidence tab.
          </div>
        )}
      </div>
    );
  }

  const container = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.1 } }
  };

  const item = {
    hidden: { opacity: 0, scale: 0.98 },
    show: { opacity: 1, scale: 1 }
  };

  const sourceNodes = reportData?.evidence?.source_nodes || [];

  const getSourceMetadata = (url: string) => {
    return sourceNodes.find((n: any) => n.url === url) || { domain: getDomain(url), title: 'Unknown Title', quality_tier: 'Unknown Tier', publication_date: 'Unknown' };
  };

  const getDomain = (url: string) => safeDomain(url);

  const renderFindingCard = (finding: any, idx: number, type: "consensus" | "disputed" | "emerging") => {
    const confRaw = finding.confidence_score || finding.confidence || 0;
    const conf = normalizeConfidence(confRaw);
    const severity = finding.severity || (conf >= 80 ? 'Critical' : conf >= 60 ? 'High' : 'Medium');
    const confColor = conf > 80 ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.4)]" : 
                      conf > 60 ? "bg-white/40 shadow-[0_0_12px_rgba(255,255,255,0.1)]" : 
                      "bg-red-600 shadow-[0_0_12px_rgba(220,38,38,0.4)]";
                      
    const borderGlow = type === "disputed" ? "border-red-900/50 hover:border-red-500/50" : 
                       type === "emerging" ? "border-yellow-900/50 hover:border-yellow-500/50" : 
                       "border-white/10 hover:border-white/20";
    
    return (
      <motion.div variants={item} key={`${type}-${idx}`} className={`bg-[#18181B] border rounded-xl shadow-2xl relative transition-all ${borderGlow}`}>
        {type === "disputed" && <div className="absolute top-0 right-0 w-32 h-32 bg-red-600/10 rounded-full blur-3xl -mr-16 -mt-16 pointer-events-none" />}
        {type === "emerging" && <div className="absolute top-0 right-0 w-32 h-32 bg-yellow-500/10 rounded-full blur-3xl -mr-16 -mt-16 pointer-events-none" />}
        
        <div className="p-6 relative z-10">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center space-x-2">
              {type === "disputed" && <ShieldAlert className="w-4 h-4 text-red-500" />}
              {type === "emerging" && <Sparkles className="w-4 h-4 text-yellow-500" />}
              {type === "consensus" && <Lightbulb className="w-4 h-4 text-white/40" />}
              <span className={`text-xs uppercase font-semibold tracking-wider ${type === "disputed" ? 'text-red-500' : type === "emerging" ? 'text-yellow-500' : 'text-white/40'}`}>
                {type === "disputed" ? "Contradiction Detected" : type === "emerging" ? "Emerging Trend" : "Consensus Finding"}
              </span>
            </div>
            {finding.severity && (
              <div className={`px-2 py-0.5 rounded text-[10px] uppercase tracking-widest font-bold border ${severity === 'Critical' ? 'bg-red-500/20 text-red-400 border-red-500/30' : severity === 'High' ? 'bg-orange-500/20 text-orange-400 border-orange-500/30' : 'bg-white/10 text-white/60 border-white/10'}`}>
                {severity} Severity
              </div>
            )}
          </div>
          
          <h4 className="font-medium text-lg leading-relaxed text-white/90 mb-6">
            {typeof finding === 'string' ? finding : 
             (finding.finding || finding.claim || (typeof finding === 'object' ? <pre className="text-xs overflow-x-auto">{JSON.stringify(finding, null, 2)}</pre> : String(finding)))
            }
          </h4>
          
          {/* INLINE METRICS & SOURCES */}
          <div className="flex flex-wrap items-center gap-4 mb-4 bg-black/40 p-3 rounded-lg border border-white/5">
            <div className="flex items-center space-x-3 pr-4 border-r border-white/10">
              <div className="flex flex-col">
                <span className="text-[10px] uppercase tracking-widest font-semibold text-white/40 mb-1">Confidence</span>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white/90">{Math.round(conf)}%</span>
                  <div className="w-16 h-1.5 bg-white/10 rounded-full overflow-hidden">
                    <motion.div 
                      initial={{ width: 0 }}
                      animate={{ width: `${Math.min(conf, 100)}%` }}
                      transition={{ duration: 1, ease: "easeOut", delay: 0.2 + (idx * 0.1) }}
                      className={`h-full rounded-full ${confColor}`} 
                    />
                  </div>
                </div>
              </div>
            </div>
            
            <div className="flex items-center space-x-3 pr-4 border-r border-white/10">
              <div className="flex flex-col">
                <span className="text-[10px] uppercase tracking-widest font-semibold text-white/40 mb-1">Claims</span>
                <div className="flex items-center space-x-2">
                  <span className="text-sm font-bold text-white/90">{finding.supporting_claims?.length || 0}</span>
                  <span className="text-[10px] text-white/40">VERIFIED</span>
                </div>
              </div>
            </div>
            
            <div className="flex flex-col">
              <span className="text-[10px] uppercase tracking-widest font-semibold text-white/40 mb-1">
                Sources ({(finding.supporting_sources?.length || 0) + (finding.contradicting_sources?.length || 0)})
              </span>
              <div className="flex flex-wrap gap-2">
                {finding.supporting_sources?.slice(0, 4).map((src: string, i: number) => {
                  const href = safeUrl(src);
                  if (!href) return null;
                  return (
                    <a key={i} href={href} target="_blank" rel="noopener noreferrer" className="inline-flex items-center px-2 py-0.5 rounded bg-white/5 hover:bg-white/10 border border-white/10 text-xs text-white/60 transition-colors">
                      {getDomain(src)}
                      <ExternalLink className="w-3 h-3 ml-1.5 opacity-50" />
                    </a>
                  );
                })}
                {finding.supporting_sources?.length > 4 && (
                  <span className="inline-flex items-center px-2 py-0.5 rounded bg-white/5 border border-white/10 text-xs text-white/40">
                    +{finding.supporting_sources.length - 4} more
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>
        
        {/* EXPANDABLE VERIFICATION PATH */}
        <div className="border-t border-white/5 bg-white/[0.02]">
          <Accordion className="w-full">
            <AccordionItem value="evidence" className="border-none">
              <AccordionTrigger className="px-6 py-4 text-xs font-semibold hover:no-underline text-white/50 hover:text-white/80 transition-colors uppercase tracking-wider">
                <div className="flex items-center">
                  <Database className="w-3.5 h-3.5 mr-2 opacity-70" />
                  Deep Verification Path
                </div>
              </AccordionTrigger>
              <AccordionContent className="px-6 pb-6">
                <div className="space-y-8">
                  
                  {/* QUOTED EVIDENCE */}
                  {finding.supporting_claims && finding.supporting_claims.length > 0 && (
                    <div className="space-y-3">
                      <h5 className="text-[10px] uppercase tracking-widest font-bold text-white/40">Extracted Evidence Claims</h5>
                      <div className="space-y-2">
                        {finding.supporting_claims.map((claim: string, cIdx: number) => (
                          <div key={cIdx} className="p-3 bg-black/30 border-l-2 border-white/20 rounded-r-md text-sm text-white/70 italic">
                            "{claim}"
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
  
                  {/* SOURCE METADATA GRID */}
                  {(finding.supporting_sources?.length > 0) && (
                    <div className="space-y-3">
                      <h5 className="text-[10px] uppercase tracking-widest font-bold text-white/40">Supporting Source Metadata</h5>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {finding.supporting_sources.map((url: string, sIdx: number) => {
                          const meta = getSourceMetadata(url);
                          const href = safeUrl(url);
                          if (!href) return null;
                          return (
                            <a key={sIdx} href={href} target="_blank" rel="noopener noreferrer" className="block p-3 bg-[#111113] border border-white/5 hover:border-white/20 rounded-lg group transition-all">
                              <div className="flex justify-between items-start mb-2">
                                <span className="text-xs font-semibold text-white/80 line-clamp-1 group-hover:text-white transition-colors">{meta.title}</span>
                                <ExternalLink className="w-3 h-3 text-white/30 shrink-0 ml-2 group-hover:text-white/70" />
                              </div>
                              <div className="flex items-center gap-2 text-[10px] uppercase tracking-wider font-medium text-white/40">
                                <span className="px-1.5 py-0.5 rounded bg-white/10 text-white/60">{meta.quality_tier}</span>
                                <span>{meta.domain}</span>
                                {meta.publication_date && meta.publication_date !== 'unknown' && (
                                  <>
                                    <span className="w-1 h-1 rounded-full bg-white/20" />
                                    <span>{meta.publication_date}</span>
                                  </>
                                )}
                              </div>
                            </a>
                          );
                        })}
                      </div>
                    </div>
                  )}
  
                  {/* VERIFICATION REASONING */}
                  {finding.confidence_explanation && (
                    <div className="space-y-3">
                      <h5 className="text-[10px] uppercase tracking-widest font-bold text-white/40">Consensus Engine Reasoning</h5>
                      <div className="p-4 bg-white/5 border border-white/10 rounded-lg">
                        <p className="text-sm text-white/80 leading-relaxed">
                          {finding.confidence_explanation}
                        </p>
                      </div>
                    </div>
                  )}
  
                </div>
              </AccordionContent>
            </AccordionItem>
          </Accordion>
        </div>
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
              {typeof item === "object" ? <pre className="text-xs overflow-x-auto">{JSON.stringify(item, null, 2)}</pre> : item}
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
            {findings.length} Verified Findings
          </div>
          <div className="px-2 py-0.5 rounded-md bg-red-500/10 border border-red-500/20 text-xs text-red-500">
            {disputed.length} Contradictions
          </div>
          {emerging.length > 0 && (
            <div className="px-2 py-0.5 rounded-md bg-yellow-500/10 border border-yellow-500/20 text-xs text-yellow-500">
              {emerging.length} Emerging
            </div>
          )}
          {/* Show verified claims count separately - NOT as findings */}
          {verifiedClaimsCount > 0 && (
            <div className="px-2 py-0.5 rounded-md bg-blue-500/10 border border-blue-500/20 text-xs text-blue-500">
              {verifiedClaimsCount} Verified Claims
            </div>
          )}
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
            
            {disputed.map((f: any, idx: number) => renderFindingCard(typeof f === 'string' ? { finding: f } : f, idx, "disputed"))}
            {emerging.map((f: any, idx: number) => renderFindingCard(typeof f === 'string' ? { finding: f } : f, idx, "emerging"))}
            {findings.map((f: any, idx: number) => renderFindingCard(typeof f === 'string' ? { finding: f } : f, idx, "consensus"))}
          </div>

        </motion.div>
      </div>
    </div>
  );
}
