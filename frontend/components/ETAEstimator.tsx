import { useEffect, useMemo, useState } from "react";
import { Clock, Hourglass, PlayCircle, Loader2 } from "lucide-react";
import { ProgressEvent } from "@/lib/api";

interface ETAEstimatorProps {
  events: ProgressEvent[];
  _isGenerating: boolean;
  hasStarted: boolean;
  startTime: number | null;
  pipelineState?: "IDLE" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS" | "CANCELLED";
  getCurrentTime?: () => number;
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
  { id: "consensus", label: "Consensus" },
  { id: "analyst", label: "Analyst" },
  { id: "validation_gate", label: "Validation Gate" },
  { id: "writer", label: "Writer" },
];

type ETAState = "UNKNOWN" | "CALCULATING" | "ESTIMATED" | "ALMOST_DONE" | "COMPLETED" | "N/A";

function formatTime(secs: number): string {
  const safeSecs = Math.max(0, Math.floor(secs));
  const m = Math.floor(safeSecs / 60).toString().padStart(2, "0");
  const s = (safeSecs % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}

export default function ETAEstimator({
  events,
  hasStarted,
  startTime,
  pipelineState,
  getCurrentTime = Date.now,
}: ETAEstimatorProps) {
  const isTerminal =
    pipelineState === "COMPLETED" ||
    pipelineState === "PARTIAL_SUCCESS" ||
    pipelineState === "FAILED" ||
    pipelineState === "CANCELLED";

  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!hasStarted || isTerminal) return;
    const interval = setInterval(() => setTick((t) => t + 1), 1000);
    return () => clearInterval(interval);
  }, [hasStarted, isTerminal]);

  const runStartedAt = useMemo((): string | null => {
    const runningEvent = events.find((e) => e.type === "state" && e.status === "RUNNING");
    if (runningEvent && runningEvent.run_started_at) {
      return runningEvent.run_started_at;
    }
    return null;
  }, [events]);

  const terminalTimestamp = useMemo((): number | null => {
    if (!isTerminal) return null;
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === "state" && events[i].timestamp) {
        const ts = new Date(events[i].timestamp).getTime();
        if (Number.isFinite(ts)) return ts;
      }
    }
    return null;
  }, [events, isTerminal]);

  const displayElapsed = useMemo((): number => {
    void tick;
    const endMs = isTerminal ? (terminalTimestamp ?? getCurrentTime()) : getCurrentTime();
    if (runStartedAt) {
      return Math.max(0, Math.floor((endMs - new Date(runStartedAt).getTime()) / 1000));
    }
    if (startTime != null) {
      return Math.max(0, Math.floor((endMs - startTime) / 1000));
    }
    return 0;
  }, [runStartedAt, startTime, getCurrentTime, isTerminal, terminalTimestamp, tick]);

  const etaResult = useMemo((): { display: string; state: ETAState } => {
    if (pipelineState === "COMPLETED" || pipelineState === "PARTIAL_SUCCESS") {
      return { display: "00:00", state: "COMPLETED" };
    }
    if (pipelineState === "FAILED" || pipelineState === "CANCELLED") {
      return { display: "N/A", state: "N/A" };
    }
    if (!hasStarted || !events.length) {
      return { display: "Calculating...", state: "UNKNOWN" };
    }

    const agentMap = new Map<string, string>();
    events.forEach((e) => {
      if (e.agent && e.agent !== "system" && e.status) {
        agentMap.set(e.agent, e.status);
      }
    });
    const completedStages = Array.from(agentMap.values()).filter((s) => s === "complete").length;

    if (completedStages >= 2 && displayElapsed > 0) {
      const avgTimePerStage = displayElapsed / completedStages;
      const estimatedRemaining = Math.floor(avgTimePerStage * AGENTS.length - displayElapsed);
      if (estimatedRemaining < 30) {
        return { display: "Almost done...", state: "ALMOST_DONE" };
      }
      return { display: formatTime(estimatedRemaining), state: "ESTIMATED" };
    }
    return { display: "Calculating...", state: "CALCULATING" };
  }, [events, hasStarted, pipelineState, displayElapsed]);

  const currentStageLabel = useMemo(() => {
    if (pipelineState === "COMPLETED" || pipelineState === "PARTIAL_SUCCESS") return "Completed";
    if (pipelineState === "FAILED") return "Halted (Error)";
    if (pipelineState === "CANCELLED") return "Cancelled";

    const agentMap = new Map<string, string>();
    events.forEach((e) => {
      if (e.agent && e.agent !== "system" && e.status) {
        agentMap.set(e.agent, e.status);
      }
    });
    for (let i = AGENTS.length - 1; i >= 0; i--) {
      const status = agentMap.get(AGENTS[i].id);
      if (status === "running" || status === "complete") {
        if (status === "complete" && i + 1 < AGENTS.length) {
          return AGENTS[i + 1].label;
        }
        return AGENTS[i].label;
      }
    }
    return "Initializing...";
  }, [events, pipelineState]);

  if (!hasStarted) return null;

  const isEtaCalculating = etaResult.state === "CALCULATING" || etaResult.state === "UNKNOWN";
  const isEtaMuted = isEtaCalculating || etaResult.state === "N/A" || etaResult.state === "ALMOST_DONE";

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
          <span className="text-lg font-mono text-white/90" data-testid="elapsed-time">{formatTime(displayElapsed)}</span>
        </div>

        <div className="flex flex-col bg-black/20 rounded-md p-2 border border-white/5">
          <div className="flex items-center space-x-1.5 text-white/40 mb-1">
            <Hourglass className="w-3 h-3" />
            <span className="text-[10px] uppercase tracking-wider font-semibold">ETA</span>
            {isEtaCalculating && <Loader2 className="w-3 h-3 animate-spin text-white/40" />}
          </div>
          <span
            className={`text-lg font-mono ${
              isEtaMuted
                ? "text-white/40 text-[11px] mt-1 tracking-wider uppercase font-sans"
                : etaResult.state === "COMPLETED"
                  ? "text-green-500"
                  : "text-red-600"
            }`}
            data-testid="eta-time"
          >
            {etaResult.display}
          </span>
        </div>
      </div>
    </div>
  );
}
