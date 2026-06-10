import { ProgressEvent } from "@/lib/api";
import { CheckCircle2, Circle, Loader2, XCircle } from "lucide-react";

interface ProgressTrackerProps {
  events: ProgressEvent[];
}

export default function ProgressTracker({ events }: ProgressTrackerProps) {
  const agents = [
    { id: "planner", label: "Planner (Gemini)" },
    { id: "search", label: "Search (Tavily)" },
    { id: "extractor", label: "Extractor (Trafilatura)" },
    { id: "fact_checker", label: "Fact Checker" },
    { id: "evidence_compressor", label: "Evidence Compressor" },
    { id: "claim_verifier", label: "Claim Verifier" },
    { id: "analyst", label: "Analyst (Gemini)" },
    { id: "writer", label: "Writer (Gemini)" }
  ];
  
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

  return (
    <div className="flex flex-col space-y-4 p-4 border rounded-lg bg-white shadow-sm">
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
              {status === "error" && (
                <div className="ml-8 text-sm text-red-600 bg-red-50 p-2 rounded-md mt-1 border border-red-100">
                  <span className="font-semibold block mb-1">Reason:</span>
                  {message.replace("Error: ", "")}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
