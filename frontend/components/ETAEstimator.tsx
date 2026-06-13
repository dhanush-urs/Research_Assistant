import { useEffect, useState } from "react";
import { Clock, Hourglass, PlayCircle } from "lucide-react";
import { ProgressEvent } from "@/lib/api";

interface ETAEstimatorProps {
  events: ProgressEvent[];
  isGenerating: boolean;
  hasStarted: boolean;
  startTime: number | null;
}

const AGENTS = [
  { id: "planner", label: "Planner" },
  { id: "intent_resolver", label: "Intent Resolver" },
  { id: "mapper", label: "Mapper" },
  { id: "search", label: "Search" },
  { id: "extractor", label: "Extractor" },
  { id: "fact_checker", label: "Fact Checker" },
  { id: "claim_extractor", label: "Claim Extractor" },
  { id: "claim_verifier", label: "Claim Verifier" },
  { id: "evidence_graph", label: "Evidence Graph" },
  { id: "analyst", label: "Analyst" },
  { id: "writer", label: "Writer" }
];

export default function ETAEstimator({ events, isGenerating, hasStarted, startTime }: ETAEstimatorProps) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    let interval: NodeJS.Timeout;
    if (isGenerating && startTime) {
      interval = setInterval(() => {
        setElapsed(Math.floor((Date.now() - startTime) / 1000));
      }, 1000);
    } else if (!isGenerating && startTime) {
      // Set final elapsed time when complete
      setElapsed(Math.floor((Date.now() - startTime) / 1000));
    }
    return () => clearInterval(interval);
  }, [isGenerating, startTime]);

  if (!hasStarted) return null;

  // Determine Current Stage and Completed Stages
  let currentStageLabel = "Initializing...";
  let completedStages = 0;
  let isComplete = !isGenerating && events.length > 0 && !events.some(e => e.status === "error");

  if (isComplete) {
    currentStageLabel = "Completed";
    completedStages = AGENTS.length;
  } else if (events.some(e => e.status === "error")) {
    currentStageLabel = "Halted (Error)";
  } else {
    // Calculate based on events
    const agentMap = new Map();
    events.forEach(e => {
      if (e.agent !== "system") {
        agentMap.set(e.agent, e.status);
      }
    });

    completedStages = Array.from(agentMap.values()).filter(s => s === "complete").length;
    
    // Find the latest running agent
    for (let i = AGENTS.length - 1; i >= 0; i--) {
      const status = agentMap.get(AGENTS[i].id);
      if (status === "running" || status === "complete") {
        currentStageLabel = AGENTS[i].label;
        if (status === "complete" && i + 1 < AGENTS.length) {
           currentStageLabel = AGENTS[i+1].label;
        }
        break;
      }
    }
  }

  // Calculate ETA
  let etaDisplay = "Estimating...";
  if (isComplete) {
    etaDisplay = "00:00";
  } else if (currentStageLabel === "Halted (Error)") {
    etaDisplay = "N/A";
  } else if (completedStages >= 2 && elapsed > 0) {
    const avgTimePerStage = elapsed / Math.max(1, completedStages);
    const remainingStages = AGENTS.length - completedStages;
    const estimatedRemainingSeconds = Math.floor(avgTimePerStage * remainingStages);
    
    if (estimatedRemainingSeconds > 0) {
      const m = Math.floor(estimatedRemainingSeconds / 60).toString().padStart(2, "0");
      const s = (estimatedRemainingSeconds % 60).toString().padStart(2, "0");
      etaDisplay = `${m}:${s}`;
    } else {
       etaDisplay = "Almost done...";
    }
  }

  const formatTime = (secs: number) => {
    const m = Math.floor(secs / 60).toString().padStart(2, "0");
    const s = (secs % 60).toString().padStart(2, "0");
    return `${m}:${s}`;
  };

  return (
    <div className="grid grid-cols-1 gap-2 border border-white/10 bg-[#18181B] rounded-xl p-3 shadow-lg">
      <div className="flex items-center justify-between text-[11px] font-medium text-white/60 mb-1">
        <div className="flex items-center space-x-1.5">
          <PlayCircle className="w-3.5 h-3.5 text-red-600" />
          <span>Stage</span>
        </div>
        <span className="text-white font-semibold text-right">{currentStageLabel}</span>
      </div>
      
      <div className="grid grid-cols-2 gap-2 mt-1">
        <div className="flex flex-col bg-black/20 rounded-md p-2 border border-white/5">
          <div className="flex items-center space-x-1.5 text-white/40 mb-1">
            <Clock className="w-3 h-3" />
            <span className="text-[10px] uppercase tracking-wider font-semibold">Elapsed</span>
          </div>
          <span className="text-lg font-mono text-white/90">{formatTime(elapsed)}</span>
        </div>
        
        <div className="flex flex-col bg-black/20 rounded-md p-2 border border-white/5">
          <div className="flex items-center space-x-1.5 text-white/40 mb-1">
            <Hourglass className="w-3 h-3" />
            <span className="text-[10px] uppercase tracking-wider font-semibold">ETA</span>
          </div>
          <span className={`text-lg font-mono ${etaDisplay === "Estimating..." || etaDisplay === "N/A" || etaDisplay === "Almost done..." ? "text-white/40 text-[11px] mt-1 tracking-wider uppercase font-sans" : "text-red-600"}`}>
            {etaDisplay}
          </span>
        </div>
      </div>
    </div>
  );
}
