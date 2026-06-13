import { useEffect } from "react";
import { Activity, CheckCircle, Database, FileText } from "lucide-react";
import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { ProgressEvent } from "@/lib/api";

interface ResearchMetricsProps {
  extractionStats: { sources: number; words: number; time: number } | null;
  reportData: any;
  events: ProgressEvent[];
  liveMetrics?: { sources: number; words: number; claims: number; confidence: number };
  hasStarted?: boolean;
}

export default function ResearchMetrics({ extractionStats, reportData, events, liveMetrics, hasStarted }: ResearchMetricsProps) {
  
  const sourcesFound = extractionStats?.sources || reportData?.evidence?.total_sources || liveMetrics?.sources || 0;
  const verifiedClaims = reportData?.claims?.verified_claims || liveMetrics?.claims || 0;
  const wordsExtracted = extractionStats?.words || liveMetrics?.words || 0;
  
  const confidence = reportData?.analysis?.average_confidence || liveMetrics?.confidence || 0;
  const confidenceColor = confidence > 80 ? "text-white bg-white/10 border-white/20" : 
                          confidence > 60 ? "text-white/60 bg-white/5 border-white/10" : 
                          confidence > 0  ? "text-red-500 bg-red-950/30 border-red-900/50" :
                          "text-white/20 bg-white/5 border-white/5";
  const confidenceLabel = confidence > 80 ? "High" : confidence > 60 ? "Med" : confidence > 0 ? "Low" : "N/A";

  useEffect(() => {
    if (hasStarted) {
      console.log(`[${new Date().toISOString()}] system: METRIC_CARD_UPDATED sources=${sourcesFound} words=${wordsExtracted} claims=${verifiedClaims} confidence=${confidence}`);
    }
  }, [sourcesFound, verifiedClaims, wordsExtracted, confidence, hasStarted]);

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.1 }
    }
  };

  const item = {
    hidden: { opacity: 0, y: 10 },
    show: { opacity: 1, y: 0 }
  };

  return (
    <motion.div variants={container} initial="hidden" animate="show" className="grid grid-cols-2 gap-3">
      <motion.div variants={item} className="flex flex-col bg-[#18181B] border border-white/10 p-3 rounded-xl shadow-lg relative overflow-hidden group">
        <div className="absolute top-0 right-0 w-16 h-16 bg-red-600/10 rounded-full blur-xl -mr-8 -mt-8 pointer-events-none transition-opacity group-hover:opacity-100 opacity-50" />
        <div className="flex items-center space-x-2 text-white/50 mb-1">
          <Database className="w-3.5 h-3.5 text-white/40" />
          <span className="text-[10px] font-semibold uppercase tracking-wider">Sources</span>
        </div>
        <div className="text-2xl font-semibold text-white tracking-tight">{(sourcesFound > 0 || hasStarted) ? sourcesFound : "--"}</div>
      </motion.div>

      <motion.div variants={item} className="flex flex-col bg-[#18181B] border border-white/10 p-3 rounded-xl shadow-lg relative overflow-hidden group">
        <div className="absolute top-0 right-0 w-16 h-16 bg-red-600/10 rounded-full blur-xl -mr-8 -mt-8 pointer-events-none transition-opacity group-hover:opacity-100 opacity-50" />
        <div className="flex items-center space-x-2 text-white/50 mb-1">
          <CheckCircle className="w-3.5 h-3.5 text-white/40" />
          <span className="text-[10px] font-semibold uppercase tracking-wider">Claims</span>
        </div>
        <div className="text-2xl font-semibold text-white tracking-tight">{(verifiedClaims > 0 || hasStarted) ? verifiedClaims : "--"}</div>
      </motion.div>

      <motion.div variants={item} className="flex flex-col bg-[#18181B] border border-white/10 p-3 rounded-xl shadow-lg relative overflow-hidden group">
        <div className="absolute top-0 right-0 w-16 h-16 bg-red-600/10 rounded-full blur-xl -mr-8 -mt-8 pointer-events-none transition-opacity group-hover:opacity-100 opacity-50" />
        <div className="flex items-center space-x-2 text-white/50 mb-1">
          <FileText className="w-3.5 h-3.5 text-white/40" />
          <span className="text-[10px] font-semibold uppercase tracking-wider">Words</span>
        </div>
        <div className="text-2xl font-semibold text-white tracking-tight">{(wordsExtracted > 0 || hasStarted) ? (wordsExtracted > 999 ? (wordsExtracted / 1000).toFixed(1) + 'k' : wordsExtracted) : "--"}</div>
      </motion.div>

      <motion.div variants={item} className="flex flex-col bg-[#18181B] border border-white/10 p-3 rounded-xl shadow-lg relative overflow-hidden group">
        <div className="absolute top-0 right-0 w-16 h-16 bg-red-600/10 rounded-full blur-xl -mr-8 -mt-8 pointer-events-none transition-opacity group-hover:opacity-100 opacity-50" />
        <div className="flex items-center space-x-2 text-white/50 mb-1">
          <Activity className="w-3.5 h-3.5 text-white/40" />
          <span className="text-[10px] font-semibold uppercase tracking-wider">Confidence</span>
        </div>
        <div className="flex items-center justify-between">
          <div className="text-2xl font-semibold text-white tracking-tight">{(confidence > 0 || hasStarted) ? `${Math.round(confidence)}%` : "--"}</div>
          {confidence > 0 && (
            <span className={cn("text-[10px] font-bold px-1.5 py-0.5 rounded uppercase border", confidenceColor)}>
              {confidenceLabel}
            </span>
          )}
        </div>
      </motion.div>
    </motion.div>
  );
}
