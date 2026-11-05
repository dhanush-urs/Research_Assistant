import { ProgressEvent } from "@/lib/api";
import { CheckCircle2, Circle, Loader2, XCircle, Clock } from "lucide-react";
import { useMemo } from "react";

interface ProgressTrackerProps {
  events: ProgressEvent[];
}

const agents = [
  { id: "planner", label: "Planner" },
  { id: "intent_resolver", label: "Intent" },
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

export default function ProgressTracker({ events }: ProgressTrackerProps) {
  
  const getAgentStatus = (agent: string) => {
    const agentEvents = events.filter(e => e.agent === agent && (e.type === "progress" || e.type === "error"));
    if (agentEvents.length === 0) return { status: "waiting", message: "Waiting" };
    
    const latestEvent = agentEvents[agentEvents.length - 1];
    return { status: latestEvent.status, message: latestEvent.message };
  };

  const getIcon = (status: string) => {
    if (status === "waiting") return <Circle className="w-5 h-5 text-gray-300" />;
    if (status === "running") return <Loader2 className="w-5 h-5 text-blue-500 animate-spin" />;
    if (status === "complete") return <CheckCircle2 className="w-5 h-5 text-green-500" />;
    if (status === "error") return <XCircle className="w-5 h-5 text-red-500" />;
    return <Circle className="w-5 h-5 text-gray-300" />;
  };

  const metrics = useMemo(() => {
    return events.reduce((acc, curr) => {
      if (curr.metrics) {
        return { ...acc, ...curr.metrics };
      }
      return acc;
    }, {} as Record<string, number>);
  }, [events]);

  const eta = useMemo(() => {
    if (events.length === 0) return 0;
    const isFinished = events.some(e => e.agent === "system" && e.status === "complete");
    if (isFinished) return 0;

    const getAgentStatusLocal = (agent: string) => {
      const agentEvents = events.filter(e => e.agent === agent && (e.type === "progress" || e.type === "error"));
      if (agentEvents.length === 0) return { status: "waiting", message: "Waiting" };
      const latestEvent = agentEvents[agentEvents.length - 1];
      return { status: latestEvent.status, message: latestEvent.message };
    };

    const expectedDurations: Record<string, number> = {
      planner: 2, intent_resolver: 2, mapper: 2, search: 10,
      extractor: 30, fact_checker: 5, claim_extractor: 15,
      claim_verifier: 15, evidence_compressor: 5, analyst: 15, writer: 15
    };
    
    let totalRemaining = 0;
    let foundRunning = false;
    
    for (const agent of agents) {
      const { status } = getAgentStatusLocal(agent.id);
      if (status === "waiting") {
        totalRemaining += expectedDurations[agent.id] || 0;
      } else if (status === "running") {
        foundRunning = true;
        totalRemaining += Math.floor((expectedDurations[agent.id] || 0) / 2); // Roughly halfway done
      }
    }
    return totalRemaining > 0 ? totalRemaining : (foundRunning ? 5 : 0);
  }, [events]);

  return (
    <div className="flex flex-col space-y-4">
      {/* Live Metrics Dashboard */}
{events.length > 0 && (
        <div className="grid grid-cols-2 gap-3 p-4 border rounded-xl bg-slate-50 shadow-sm text-sm">
          <div className="flex flex-col"><span className="text-gray-500">Sources Found</span><span className="font-semibold text-lg">{metrics.sources_found || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Sources Extracted</span><span className="font-semibold text-lg">{metrics.sources_extracted || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Filtered (Irrelevant)</span><span className="font-semibold text-lg text-amber-600">{metrics.sources_filtered || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Words Extracted</span><span className="font-semibold text-lg">{metrics.words_extracted ? metrics.words_extracted.toLocaleString() : 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Claims Extracted</span><span className="font-semibold text-lg">{metrics.claims_extracted || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Verified Claims</span><span className="font-semibold text-lg text-blue-600">{metrics.claims_verified || 0}</span></div>
        </div>
      )}

      {/* Pipeline Status */}
      <div className="flex flex-col space-y-4 p-4 border rounded-xl bg-white shadow-sm overflow-y-auto max-h-[400px]">
        <h3 className="font-semibold text-lg">Pipeline Status</h3>
        <div className="space-y-3">
          {agents.map(({ id: agent, label }) => {
            const { status, message } = getAgentStatus(agent);
            return (
              <div key={agent} className="flex flex-col space-y-1">
                <div className="flex items-center space-x-3">
                  {getIcon(status)}
                  <span className={`font-medium w-48 ${status === 'error' ? 'text-red-600' : ''}`}>
                    {status === "error" ? `${label} Failed` : label}
                  </span>
                  {status !== "error" && <span className="text-gray-600 text-sm">{message}</span>}
                </div>
                {status === "error" && (() => {
                  const rawMessage = message || "Unknown error";
                  const isRateLimit = rawMessage.toLowerCase().includes("429") || rawMessage.toLowerCase().includes("quota") || rawMessage.toLowerCase().includes("rate limit") || rawMessage.toLowerCase().includes("401");
                  const displayMessage = isRateLimit 
                    ? "Provider rate limit reached. Retry later or configure another model." 
                    : rawMessage.replace("Error: ", "");
                  
                  return (
                    <div className="ml-8 text-sm text-red-600 bg-red-50 p-2 rounded-md mt-1 border border-red-100">
                      <span className="font-semibold block mb-1">Reason:</span>
                      {displayMessage}
                    </div>
                  );
                })()}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
