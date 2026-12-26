import { ProgressEvent } from "@/lib/api";
import { CheckCircle2, Circle, XCircle, AlertTriangle } from "lucide-react";
import { cn } from "@/lib/utils";
import { motion } from "framer-motion";

interface PipelineTimelineProps {
  events: ProgressEvent[];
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

export default function PipelineTimeline({ events }: PipelineTimelineProps) {
  const getAgentStatus = (agent: string) => {
    const agentEvents = events.filter(
      (e) => e.agent === agent && (e.type === "progress" || e.type === "error" || e.status === "complete")
    );
    if (agentEvents.length === 0) {
      return { status: "waiting", message: "Pending" };
    }
    const latestEvent = agentEvents[agentEvents.length - 1];
    return { status: latestEvent.status, message: latestEvent.message || "Running..." };
  };

  const container = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.04 } },
  };
  const item = {
    hidden: { opacity: 0, x: -10 },
    show: { opacity: 1, x: 0 },
  };

  return (
    <div className="flex flex-col bg-[#18181B] border border-white/10 rounded-xl overflow-hidden shadow-lg h-full">
      <motion.div variants={container} initial="hidden" animate="show" className="p-4 overflow-y-auto flex-1 relative custom-scrollbar space-y-1">
        {AGENTS.map((agent, index) => {
          const { status, message } = getAgentStatus(agent.id);
          const isLast = index === AGENTS.length - 1;

          return (
            <motion.div variants={item} key={agent.id} className="relative pl-6 pb-4">
              {!isLast && (
                <div
                  className={cn(
                    "absolute left-[9px] top-4 w-px h-[calc(100%+4px)] transition-colors duration-500",
                    status === "complete" ? "bg-white/20" : "bg-white/5"
                  )}
                />
              )}

              <div className="absolute left-[9px] top-1.5 -translate-x-1/2 bg-[#18181B] flex items-center justify-center">
                {status === "waiting" && <Circle className="w-2.5 h-2.5 text-white/10 fill-[#18181B] border-[1.5px] border-white/10 rounded-full" />}
                {status === "running" && (
                  <div className="relative flex items-center justify-center w-2.5 h-2.5">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-600 opacity-75"></span>
                    <span className="relative inline-flex rounded-full h-2 w-2 bg-red-600"></span>
                  </div>
                )}
                {status === "complete" && <CheckCircle2 className="w-3.5 h-3.5 text-white/40 fill-white/5" />}
                {status === "warning" && <AlertTriangle className="w-3.5 h-3.5 text-yellow-500" />}
                {status === "error" && <XCircle className="w-3.5 h-3.5 text-red-600 fill-red-600/20" />}
              </div>

              <div className="flex flex-col -mt-1 space-y-0.5">
                <span
                  className={cn(
                    "font-medium text-[13px] tracking-tight transition-colors duration-300",
                    status === "waiting" ? "text-white/20" :
                    status === "error" ? "text-red-500" :
                    status === "warning" ? "text-yellow-500" :
                    status === "running" ? "text-white" : "text-white/60"
                  )}
                >
                  {agent.label}
                </span>

                {status !== "waiting" && (
                  <motion.span
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    className={cn(
                      "text-[11px] leading-tight",
                      status === "error" ? "text-red-500/80 font-medium" :
                      status === "warning" ? "text-yellow-500/80" :
                      status === "running" ? "text-red-500" : "text-white/30"
                    )}
                  >
                    {status === "error" ? message?.replace("Error: ", "") : message}
                  </motion.span>
                )}
              </div>
            </motion.div>
          );
        })}
      </motion.div>
    </div>
  );
}
