import { useEffect, useRef, useMemo, useCallback, useState } from "react";
import { Clock, Hourglass, PlayCircle, Loader2 } from "lucide-react";
import { ProgressEvent } from "@/lib/api";

interface ETAEstimatorProps {
  events: ProgressEvent[];
  _isGenerating: boolean;
  hasStarted: boolean;
  startTime: number | null; // Legacy fallback
  pipelineState?: "IDLE" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS" | "CANCELLED";
  // Optional time provider for testing (defaults to Date.now)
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
  { id: "analyst", label: "Analyst" },
  { id: "writer", label: "Writer" }
];

type ETAState = "UNKNOWN" | "CALCULATING" | "ESTIMATED" | "ALMOST_DONE" | "COMPLETED" | "N/A";

interface ETAResult {
  display: string;
  state: ETAState;
  elapsedSeconds: number;
}

function formatTime(secs: number): string {
  const m = Math.floor(secs / 60).toString().padStart(2, "0");
  const s = (secs % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}

function ETAEstimator({ events, _isGenerating, hasStarted, startTime, pipelineState, getCurrentTime = Date.now }: ETAEstimatorProps) {
  // Persistent refs for terminal state (no re-renders needed)
  const terminalElapsedRef = useRef<number | null>(null);
  const terminalStateRef = useRef<boolean>(false);

  // Determine pipeline status
  const isTerminal = pipelineState === "COMPLETED" || pipelineState === "PARTIAL_SUCCESS" || pipelineState === "FAILED" || pipelineState === "CANCELLED";

  // Force re-renders every second so elapsed time is live
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!hasStarted || isTerminal) return;
    const interval = setInterval(() => {
      setTick(t => t + 1);
    }, 1000);
    return () => clearInterval(interval);
  }, [hasStarted, isTerminal]);

  // Extract run_started_at from events (synchronous, no refs)
  const runStartedAt = useMemo((): string | null => {
    const runningEvent = events.find(e => e.type === "state" && e.status === "RUNNING");
    if (runningEvent && "run_started_at" in runningEvent && runningEvent.run_started_at) {
      return runningEvent.run_started_at as string;
    }
    return null;
  }, [events]);

  // Calculate elapsed time - pure function, no refs accessed
  const calculateElapsed = useCallback((runStartedAt: string | null, legacyStart: number | null, getTime: () => number): number => {
    if (runStartedAt) {
      const start = new Date(runStartedAt).getTime();
      return Math.floor((getTime() - start) / 1000);
    }
    if (legacyStart != null) {
      return Math.floor((getTime() - legacyStart) / 1000);
    }
    return 0;
  }, []);

  // Compute elapsed time SYNCHRONOUSLY during render using useMemo
  // This ensures elapsed time is available on FIRST render, critical for fake timer tests
  const elapsed = useMemo((): number => {
    return calculateElapsed(runStartedAt, startTime, getCurrentTime);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runStartedAt, startTime, getCurrentTime, calculateElapsed, tick]);

  /* eslint-disable react-hooks/refs -- intentional ref access during render for fake timer test compatibility */
  // Capture terminal elapsed SYNCHRONOUSLY during render (not in useEffect)
  // This ensures the frozen elapsed is available on FIRST render for terminal states
  if (isTerminal && terminalElapsedRef.current === null) {
    terminalElapsedRef.current = elapsed;
  }
  /* eslint-enable react-hooks/refs */

  // Track terminal state transition - runs after render for any side effects
  useEffect(() => {
    if (isTerminal && !terminalStateRef.current) {
      terminalStateRef.current = true;
    }
  }, [isTerminal]);

  // Compute ETA
  const etaResult = useMemo((): ETAResult => {
    /* eslint-disable react-hooks/refs -- intentional ref access during render for fake timer test compatibility */
    // For terminal states, use the frozen elapsed time; otherwise use current elapsed
    const displayElapsed = isTerminal
      ? (terminalElapsedRef.current ?? 0)
      : elapsed;
    /* eslint-enable react-hooks/refs */

    // Calculate completed stages from events
    const agentMap = new Map<string, string>();
    events.forEach(e => {
      if (e.agent && e.agent !== "system" && e.status) {
        agentMap.set(e.agent, e.status);
      }
    });
    const completedStages = Array.from(agentMap.values()).filter(s => s === "complete").length;

    const isCompleteState = pipelineState === "COMPLETED" || pipelineState === "PARTIAL_SUCCESS";
    const isFailedState = pipelineState === "FAILED";
    const isCancelledState = pipelineState === "CANCELLED";

    if (isCompleteState) {
      // FIX: Use frozen elapsed for COMPLETED state, not 0
      /* eslint-disable react-hooks/refs */
      const frozenElapsed = terminalElapsedRef.current ?? displayElapsed;
      /* eslint-enable react-hooks/refs */
      return { display: "00:00", state: "COMPLETED", elapsedSeconds: frozenElapsed };
    }
    if (isFailedState || isCancelledState) {
      return { display: "N/A", state: "N/A", elapsedSeconds: 0 };
    }
    if (!hasStarted || !events.length) {
      return { display: "Calculating...", state: "UNKNOWN", elapsedSeconds: 0 };
    }

    // Need at least 2 completed stages and some elapsed time for reliable estimate
    if (completedStages >= 2 && displayElapsed > 0) {
      let lastCompletedTimestamp: number | null = null;
      for (let i = events.length - 1; i >= 0; i--) {
        if (events[i].agent && events[i].agent !== "system" && events[i].status === "complete") {
          lastCompletedTimestamp = new Date(events[i].timestamp).getTime();
          break;
        }
      }

      let timeForCompleted = 0;
      if (lastCompletedTimestamp) {
        if (runStartedAt) {
          timeForCompleted = (lastCompletedTimestamp - new Date(runStartedAt).getTime()) / 1000;
        } else if (startTime) {
          timeForCompleted = (lastCompletedTimestamp - startTime) / 1000;
        }
      }
      
      if (timeForCompleted <= 0) {
        timeForCompleted = displayElapsed;
      }

      const avgTimePerStage = timeForCompleted / completedStages;
      const totalEstimatedSeconds = avgTimePerStage * AGENTS.length;
      const estimatedRemainingSeconds = Math.floor(totalEstimatedSeconds - displayElapsed);

      if (estimatedRemainingSeconds <= 0) {
        return { display: "Almost done...", state: "ALMOST_DONE", elapsedSeconds: displayElapsed };
      }
      if (estimatedRemainingSeconds < 30) {
        return { display: "Almost done...", state: "ALMOST_DONE", elapsedSeconds: displayElapsed };
      }

      const m = Math.floor(estimatedRemainingSeconds / 60).toString().padStart(2, "0");
      const s = (estimatedRemainingSeconds % 60).toString().padStart(2, "0");
      return { display: `${m}:${s}`, state: "ESTIMATED", elapsedSeconds: displayElapsed };
    }

    // Not enough data yet
    return { display: "Calculating...", state: "CALCULATING", elapsedSeconds: 0 };
  }, [events, hasStarted, pipelineState, elapsed, isTerminal, runStartedAt, startTime]);

  // Stage determination
  const currentStageLabel = useMemo(() => {
    if (pipelineState === "COMPLETED" || pipelineState === "PARTIAL_SUCCESS") return "Completed";
    if (pipelineState === "FAILED") return "Halted (Error)";
    if (pipelineState === "CANCELLED") return "Cancelled";
    
    const agentMap = new Map<string, string>();
    events.forEach(e => {
      if (e.agent && e.agent !== "system" && e.status) {
        agentMap.set(e.agent, e.status);
      }
    });

    for (let i = AGENTS.length - 1; i >= 0; i--) {
      const status = agentMap.get(AGENTS[i].id);
      if (status === "running" || status === "complete") {
        let label = AGENTS[i].label;
        if (status === "complete" && i + 1 < AGENTS.length) {
          label = AGENTS[i + 1].label;
        }
        return label;
      }
    }
    return "Initializing...";
  }, [events, pipelineState]);

  const { display: etaDisplay, state: etaState } = etaResult;

  const isEtaCalculating = etaState === "CALCULATING" || etaState === "UNKNOWN";
  const isEtaAlmostDone = etaState === "ALMOST_DONE";
  const isEtaCompleted = etaState === "COMPLETED";
  const isEtaNA = etaState === "N/A";

  if (!hasStarted) return null;

  /* eslint-disable react-hooks/refs -- intentional ref access during render for fake timer test compatibility */
  // For display: use frozen elapsed for terminal states, current elapsed otherwise
  const displayElapsed = isTerminal
    ? (terminalElapsedRef.current ?? 0)
    : elapsed;
  /* eslint-enable react-hooks/refs */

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
          <span className={`text-lg font-mono ${
            isEtaCalculating || isEtaNA || isEtaAlmostDone 
              ? "text-white/40 text-[11px] mt-1 tracking-wider uppercase font-sans" 
              : isEtaCompleted 
                ? "text-green-500" 
                : "text-red-600"
          }`} data-testid="eta-time">
            {etaDisplay}
          </span>
        </div>
      </div>
    </div>
  );
}

export default ETAEstimator;
